// Next steps in Chat (ORCH-6356, the owner's pick: draft E): under a ticket card, only once it is closed (Done), at most two
// quiet next steps. A click writes the ask into the message box and sends nothing; x hides them for this ticket (also
// after a reload); the chat's menu turns them off and on. With pictures at 1280, 1920 and 390.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
module.exports = {
  name: 'Chat: next steps after Done, into the box, hide, never and again',
  covers: ['page:chat'],
  async run({ page, open, reload, act, must, orch, until, shot }) {
    const words = 'Compare three venues for the summer party';
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page textarea[data-thread]').fill(words);
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    const id = idOf(orch('ticket', 'new', words));
    orch('check', 'add', id, 'Compare the venues');
    orch('check', 'done', id, 'c1', '--note', 'Three venues compared');
    orch('ticket', 'status', id, 'done', '--summary', 'Seebad Enge fits best');
    orch('chat', 'reply', 'The result is ready. Seebad Enge fits best.', '--ref', 'ticket:' + id);
    const state = await until(s => (s.chat?.chats || []).some(c => c.title === words && c.count >= 2), 'the answer in its chat');
    await open('#chat/' + state.chat.chats.find(c => c.title === words).id);

    const card = page.locator('.chat-page .chat-ticket').last(), next = page.locator('.chat-page .chat-next');
    await card.getByRole('button', { name: /^(Suggested )?Done/ }).waitFor();
    must(!(await next.count()), 'next steps show before the ticket is Done');
    await card.getByRole('button', { name: /^(Suggested )?Done/ }).click();
    await next.waitFor({ timeout: 30000 });
    const steps = next.locator('[data-hc="next"]');
    must((await steps.count()) === 2, 'not exactly two next steps');
    must(!/link|answers/i.test((await steps.allInnerTexts()).join(' ')), 'a step needs a part that is off');

    const box = page.locator('.chat-page textarea[data-thread]'), before = await page.locator('.chat-page .chat-out').count();
    await box.fill('Thank you!');
    await steps.first().click();
    must(/^Thank you!\n\nTurn the result of \S+ into one page/.test(await box.inputValue()), 'the ask is not under the typed words: ' + await box.inputValue());
    must((await next.innerText()).includes('Nothing happens until you press Send'), 'nothing says that it is not sent');
    must((await page.locator('.chat-page .chat-out').count()) === before, 'the click sent a message');

    // sent or taken out: the line goes; from "Run a command" the sentence goes into the chat, never on the command line
    await box.fill('');
    await page.waitForFunction(() => !document.querySelector('.chat-page .chat-next-said')?.textContent);
    await page.locator('.chat-page [data-key="hc-plus"] > summary').click();
    await page.locator('.chat-page [data-key="hc-plus"]').getByText('Run a command').click();
    await page.locator('.chat-page .composer-command').waitFor();
    await steps.first().click();
    must(!(await page.locator('.chat-page .composer-command').count()), 'the box still takes commands');
    must(/^Turn the result of/.test(await box.inputValue()), 'the ask is not in the chat box');

    const was = page.viewportSize();
    try {
      for (const [w, tall] of [[1280, 800], [1920, 1080], [390, 844]]) {
        await page.setViewportSize({ width: w, height: tall });
        await next.scrollIntoViewIfNeeded();
        must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page scrolls sideways at ' + w);
        const tops = await next.locator('.btn').evaluateAll(all => all.map(b => { const r = b.getBoundingClientRect(); return [Math.round(r.top + r.height / 2), r.height]; }));
        must(tops.every(t => Math.abs(t[0] - tops[0][0]) < 4), 'the steps wrap at ' + w);
        if (w === 390) must(tops.every(t => t[1] >= 44), 'a step is under 44 px on the phone');
      }
    } finally { await page.setViewportSize(was); }
    await shot('steps');

    const menu = async () => {
      await page.locator('.chat-page [data-key="hc-chat-menu"] > summary').click();
      await page.locator('.chat-page [data-key="hc-menu-next-never"]').click();
    };
    await menu();
    await next.waitFor({ state: 'detached' });
    await reload();
    must(!(await next.count()), 'Never is forgotten after a reload');
    await menu();
    await next.waitFor();
    await next.locator('[data-hc="next-hide"]').click();
    await next.waitFor({ state: 'detached' });
    await reload();
    await card.waitFor();
    must(!(await next.count()), 'x is forgotten after a reload');
  },
};
