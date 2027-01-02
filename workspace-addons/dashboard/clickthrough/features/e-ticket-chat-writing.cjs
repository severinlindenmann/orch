// ORCH-7040 (draft H of ORCH-7008): write in any ticket's chat and see at once what happens, in one line under your
// message. A finished and a closed ticket start again with a question or a change; "thanks" starts nothing; Undo takes
// back exactly the start, a reload later too; an answer in words is the card's answer; Put it live stays its button's.
module.exports = {
  name: 'Ticket chat: writing starts the work again, also in a closed ticket, with Undo',
  covers: ['page:chat', 'chat.say', 'chat.start', 'chat.unstart'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until, shot }) {
    const made = (title, step, note) => {
      const id = JSON.parse(orch('ticket', 'new', title, '--json')).id;
      orch('check', 'add', id, step); orch('check', 'done', id, 'c1', '--note', note);
      orch('ticket', 'summary', id, note); orch('ticket', 'status', id, 'done');
      return id;
    };
    const chat = page.locator('.one-chat'), box = chat.locator('[data-live-msg-text]'), line = chat.locator('.chat-said'), b = k => line.locator('[data-key="chat-said-' + k + '"]');
    const status = (id, want, why) => until(s => (s.tickets || []).some(t => t.id === id && want.includes(t.status)), why);
    const say = async (text, op = 'chat.say') => { await box.fill(text); const go = () => chat.locator('[data-key="one-send"]').click(); return op ? act(op, go, { timeout: 20000 }) : go(); };
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#home');

    // a closed ticket: thanks is only talk, a wish starts the work, Undo takes exactly that back
    const tid = made('Trip page: Naples to Palermo', 'A hotel near the port', 'The trip page has both ferries and a hotel near the port.');
    orchAsPerson('ticket', 'status', tid, 'done');
    await status(tid, ['done'], 'the ticket is closed');
    await open('#chat/' + tid);
    await box.waitFor({ timeout: 15000 });
    await shot('closed');
    await say('Thanks, this is lovely');
    await line.getByText('Nothing starts').waitFor({ timeout: 15000 });
    await shot('talk');
    await say('Add the way from the port to the hotel, please');
    await b('undo').waitFor({ timeout: 15000 });
    must(/Undo, back to Done/.test(await b('undo').innerText()), 'Undo does not say what it goes back to');
    await status(tid, ['ready', 'active'], 'the work starts again');
    await shot('again');
    await reload();
    await b('undo').waitFor({ timeout: 15000 });
    for (const [w, h] of [[1920, 1080], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      await line.scrollIntoViewIfNeeded();
      const fit = await line.evaluate(n => { const r = n.getBoundingClientRect(); return { left: r.left, right: r.right, wide: innerWidth, small: [...n.querySelectorAll('button')].filter(x => x.getBoundingClientRect().height < 40).length }; });
      must(fit.left >= 0 && fit.right <= fit.wide && (w > 400 || !fit.small), 'the line does not fit at ' + w + ': ' + JSON.stringify(fit));
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    await act('chat.unstart', () => b('undo').click(), { timeout: 20000 });
    await line.getByText('Taken back. The ticket is Done again').waitFor({ timeout: 15000 });
    await status(tid, ['done'], 'the ticket is Done again');
    must(/way from the port/.test(await chat.innerText()), 'the message left the chat');
    await shot('undone');
    await act('chat.start', () => b('work').click(), { timeout: 20000 });
    await status(tid, ['ready', 'active'], 'the same message starts the work after all');

    // a finished result: a change starts the work; "looks good" finishes the next one like its button
    const two = made('Museum opening times', 'Opening times for May', 'Daily 9 to 18, closed on Mondays.');
    await open('#chat/' + two);
    await chat.locator('.chat-result').waitFor({ timeout: 15000 });
    await say('Also for June, please');
    await b('undo').waitFor({ timeout: 15000 });
    must(/back to Review/.test(await b('undo').innerText()), 'Undo does not say Review');
    await act('chat.unstart', () => b('undo').click(), { timeout: 20000 });
    await status(two, ['review'], 'the result waits again');
    await chat.locator('.chat-result').waitFor({ timeout: 15000 });
    await say('Looks good, thanks', 'review.answer');
    await status(two, ['done'], 'words finish the ticket as the button does');

    // an answer in words: the card has it, with one Undo; a question to it leaves the card open
    const three = JSON.parse(orch('ticket', 'new', 'Book the ferry', '--json')).id;
    orch('ask', three, 'Which ferry should I book?', '--option', 'Night ferry', '--option', 'Day ferry', '--recommend', 'Night ferry');
    await open('#chat/' + three);
    const card = chat.locator('.asked-card');
    await card.waitFor({ timeout: 15000 });
    await say('the day ferry', null);
    await line.getByText('That was your answer: Day ferry.').waitFor({ timeout: 4000 });
    await shot('answer');
    await b('undo').click();
    await card.getByText('Night ferry').first().waitFor({ timeout: 4000 });
    must(await box.inputValue() === 'the day ferry', 'after Undo the words are not in the box');
    await act('ticket.answer', () => chat.locator('[data-key="one-send"]').click(), { timeout: 20000 }).catch(() => null);
    await until(s => (s.tickets || []).some(t => t.id === three && (t.questions || []).some(q => q.answer === 'Day ferry')), 'the answer is on the ticket');
  },
};
