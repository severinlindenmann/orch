// ORCH-7008 (the step all three chat drafts share): a finished ticket's review card stands inside its chat: the picture,
// what you got, Later and Done on the card, and the message box right below it. Later folds it to one line and it still
// waits; a message written below goes to the helper and its next result is a new card below it; Done has the same Undo as an answer and then
// finishes the ticket, a reload later too. Beside Review's own card the chat does not show it a second time.
const PAGE = `<body style="margin:0;font:16px system-ui;background:#eef3f6;color:#17212b">
<div style="background:#12344d;color:#fff;padding:28px 36px"><div style="opacity:.75">5 May · 2 people</div><h1 style="margin:6px 0 0;font-size:34px">Naples to Palermo</h1></div>
<div style="padding:24px 36px;display:grid;gap:14px">
<div style="background:#fff;border-radius:10px;padding:18px 22px;display:flex"><b style="flex:1">Night ferry, 20:15 to 06:30</b><span>€148</span></div>
<div style="background:#fff;border-radius:10px;padding:18px 22px;display:flex"><b style="flex:1">Day ferry, 09:00 to 19:10</b><span>€104</span></div>
<div style="background:#dff2e6;border-radius:10px;padding:18px 22px;display:flex"><b style="flex:1">Albergo Molo, 6 minutes from the port</b><span>€96</span></div></div></body>`;

module.exports = {
  name: 'Ticket chat: the review card inside the chat, Later, Done and Undo',
  covers: ['page:chat', 'review.answer', 'chat.say'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until, shot, workspace }) {
    const path = require('node:path');
    const draw = await page.context().newPage();
    await draw.setViewportSize({ width: 900, height: 600 });
    await draw.setContent(PAGE);
    await draw.screenshot({ path: path.join(workspace, 'trip-page-1280.png') });
    await draw.setViewportSize({ width: 390, height: 600 });
    await draw.screenshot({ path: path.join(workspace, 'trip-page-390.png') });
    await draw.close();

    const tid = JSON.parse(orch('ticket', 'new', 'Trip page: Naples to Palermo', '--json')).id;
    orch('ticket', 'tidy', tid, 'Trip page: Naples to Palermo', '--description', 'One page for the trip on 5 May.',
      '--done-when', 'Both ferries with their price; A hotel near the port');
    orch('chat', 'reply', 'I compare the night ferry and the day ferry first, then I look for a hotel near the port.', '--ticket', tid);
    orch('check', 'add', tid, 'Both ferries with their price');
    orch('check', 'done', tid, 'c1', '--file', 'trip-page-1280.png', '--title', 'The trip page', '--summary', 'Night ferry €148, day ferry €104, for two');
    orch('check', 'add', tid, 'A hotel near the port');
    orch('check', 'done', tid, 'c2', '--file', 'trip-page-390.png', '--title', 'On a phone', '--summary', 'Albergo Molo, 6 minutes on foot, €96 for the night');
    orch('ticket', 'summary', tid, 'The trip page has both ferries and a hotel near the port.');
    orch('ticket', 'status', tid, 'done');
    const waits = s => (s.review?.cards || []).some(c => c.id === 'core:review:' + tid);
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#home');
    await until(waits, 'the result waits for review', 120);

    await open('#chat/' + tid);
    const chat = page.locator('.one-chat'), card = chat.locator('.chat-result'), key = k => chat.locator('[data-key="chat-result-' + k + '-' + tid + '"]');
    await card.waitFor({ timeout: 15000 });
    must((await card.count()) === 1, 'the card shows more than once');
    await page.waitForFunction(() => { const i = document.querySelector('.chat-result-pic img'); return !!i && i.complete && i.naturalWidth > 0; }, null, { timeout: 15000 });
    const words = await card.innerText();
    must(/both ferries and a hotel near the port/.test(words) && /Night ferry €148/.test(words) && /Albergo Molo/.test(words), 'the card does not say what you got: ' + words);
    must(!/Keep working/.test(words), "the card names Review's buttons: " + words);
    await shot('card');

    // the picture opens large, with the other one a step away
    await key('pic').click();
    const viewer = page.locator('dialog.review-viewer[open]');
    await viewer.getByText('1 of 2').waitFor();
    await page.keyboard.press('Escape');
    await viewer.waitFor({ state: 'hidden' });

    // Later: one line, still waiting; Show brings it back
    await key('later').click();
    await key('show').waitFor();
    must(/It still waits for you/.test(await card.innerText()) && !(await key('done').count()), 'Later did not fold the card');
    await shot('later');
    await key('show').click();
    await key('done').waitFor();

    // write right below it: a helper goes on with the words, the next result is a new card below them
    await chat.locator('[data-live-msg-text]').fill('Is breakfast included at the hotel?');
    await act('chat.say', () => chat.locator('[data-key="one-send"]').click());
    await chat.locator('.live-chat-msg[data-w=y]', { hasText: 'Is breakfast included' }).first().waitFor({ timeout: 15000 });
    await until(s => (s.tickets || []).some(t => t.id === tid && t.status === 'active'), 'the ticket is worked on again');
    await card.waitFor({ state: 'detached', timeout: 15000 });
    orch('chat', 'reply', 'Yes, breakfast is included at Albergo Molo. It is on the page now.', '--ticket', tid);
    orch('ticket', 'summary', tid, 'The trip page now says that breakfast is included at the hotel.');
    orch('ticket', 'status', tid, 'done');
    await card.getByText('breakfast is included at the hotel').waitFor({ timeout: 30000 });
    must(await page.evaluate(() => { const c = document.querySelector('.one-chat .chat-result'), m = [...document.querySelectorAll('.one-chat .live-chat-msg[data-w=y]')].pop();
      return !!c && !!m && !!(m.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING); }), 'the new result does not stand below the message');
    await shot('next-result');

    // a phone: everything of the card fits the width, its buttons are big enough to press
    await page.setViewportSize({ width: 390, height: 844 });
    await card.scrollIntoViewIfNeeded();
    const fit = await card.evaluate(c => { const r = c.getBoundingClientRect(); return { left: r.left, right: r.right, over: [...c.querySelectorAll('*')].filter(x => x.getBoundingClientRect().right > r.right + 1).length,
      small: [...c.querySelectorAll('button,a')].filter(b => b.getBoundingClientRect().height < 40).map(b => b.textContent + b.getBoundingClientRect().height) }; });
    must(fit.left >= 0 && fit.right <= 390 && !fit.over && !fit.small.length, 'the card does not fit a phone: ' + JSON.stringify(fit));
    await page.setViewportSize({ width: 1280, height: 800 });

    // Review beside its own card: the chat there does not show the card again
    await open('#review?card=' + encodeURIComponent('core:review:' + tid) + '&ticket=' + tid + '&tab=chat');
    await page.locator('.review-ticket .one-chat .live-chat-msg').first().waitFor({ timeout: 15000 });
    must(!(await page.locator('.review-ticket .chat-result').count()), 'the card stands twice on Review');

    // Done: Undo brings it back, then it finishes the ticket
    await open('#chat/' + tid);
    await key('done').click();
    const over = await page.evaluate(() => { const b = document.querySelector('.one-chat-foot').getBoundingClientRect(), t = [...document.querySelectorAll('button')].find(x => /^Undo/.test(x.textContent) && x.offsetParent)?.getBoundingClientRect(); return !t || (t.bottom > b.top && t.right > b.left && t.left < b.right); });
    must(!over, 'Undo is not there, or its toast covers the message box');
    await page.getByRole('button', { name: /^Undo/ }).first().click();
    await key('done').waitFor();
    must(await key('done').evaluate(b => b === document.activeElement), 'after Undo the keyboard is not on Done');
    await act('review.answer', () => key('done').click(), { timeout: 20000 });
    await until(s => (s.tickets || []).some(t => t.id === tid && t.status === 'done'), 'the ticket is done');
    await reload();
    await chat.locator('[data-key="one-closed"]').waitFor({ timeout: 15000 });
    must(await card.count() === 1 && await key('again').count() === 1 && !(await key('done').count()), 'after Done and a reload the result is not one line with Open again');
    must(!orchAsPerson('review', 'list', '--json').includes('core:review:' + tid), 'the result still waits for review');
    must(!/Close it/.test(await chat.innerText()) && /Open again/.test(await chat.innerText()), 'the chat does not say Done in one word: ' + await chat.innerText());
    await shot('done');

    // Done and the page closed at once: the answer is sent all the same; meanwhile nothing can be written below
    const two = (/\[(t_[A-Za-z0-9]+)\]/.exec(orch('ticket', 'new', 'Museum opening times')) || [])[1];
    orch('check', 'add', two, 'Opening times for May');
    orch('check', 'done', two, 'c1', '--note', 'Daily 9 to 18, closed on Mondays');
    orch('ticket', 'summary', two, 'The opening times are on the page.');
    orch('ticket', 'status', two, 'done');
    await open('#chat/' + two);
    await page.locator('.one-chat [data-key="chat-result-done-' + two + '"]').click();
    await chat.locator('[data-key="one-closed"]').waitFor({ timeout: 4000 });
    must(!(await chat.locator('[data-live-msg-text]').count()), 'a message can be written while Done waits for its Undo');
    await page.reload();
    await until(s => (s.tickets || []).some(t => t.id === two && t.status === 'done'), 'Done was lost when the page closed at once');
  },
};
