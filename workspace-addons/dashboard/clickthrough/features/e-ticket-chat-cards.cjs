// ORCH-7038: everything you decide on or look at stands as a card in its ticket's chat: Question, Choice, Ideas, Before
// and after, Changed words, Pictures, Document and Numbers. The newest stands open, older ones are a line that opens in
// place; an answer has its Undo and folds to one line with Change or Open again; Review shows the same answer, and an
// answer given there meanwhile is refused here.
const shotPage = (title, tint) => `<body style="margin:0;font:16px system-ui;background:#eef3f6;color:#17212b"><div style="background:${tint};color:#fff;padding:28px 36px"><h1 style="margin:0;font-size:34px">${title}</h1></div>
<div style="padding:24px 36px;display:grid;gap:14px"><div style="background:#fff;border-radius:10px;padding:18px 22px">Night ferry, 20:15 to 06:30 · €148</div><div style="background:#fff;border-radius:10px;padding:18px 22px">Albergo Molo, 6 minutes from the port · €96</div></div></body>`;

module.exports = {
  name: 'Ticket chat: every card you decide on or look at, its answers, Undo, Change and Open again',
  covers: ['page:chat', 'review.answer', 'question.discard'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until, shot, workspace }) {
    const path = require('node:path'), fs = require('node:fs');
    const draw = await page.context().newPage();
    await draw.setViewportSize({ width: 900, height: 600 });
    for (const [name, tint] of [['trip-old', '#5b6b77'], ['trip-new', '#12344d'], ['trip-sea', '#0f766e']]) { await draw.setContent(shotPage('Naples to Palermo', tint)); await draw.screenshot({ path: path.join(workspace, name + '.png') }); }
    await draw.close();
    const write = (name, text) => fs.writeFileSync(path.join(workspace, name), text);
    write('mail-old.md', 'Dear guest,\n\nYour booking is confirmed.\n\nClick the link to pay.');
    write('mail-new.md', 'Dear guest,\n\nYour table is booked for 5 May at 19:30.\n\nYou pay at the restaurant.');
    write('trip-plan.md', '# Plan for the trip\n\nWe take the night ferry, so the first day starts in Palermo.\n\nThe hotel is six minutes from the port and serves breakfast from seven.\n\nThe museum is closed on Mondays, so it moves to Tuesday.');
    write('costs.json', JSON.stringify({ headline: 'The trip costs €412 for two', chart: { unit: ' €', bars: [{ label: 'Ferry', value: 148 }, { label: 'Hotel', value: 192 }, { label: 'Museum', value: 24 }, { label: 'Food', value: 48 }] } }));

    const tid = JSON.parse(orch('ticket', 'new', 'Trip page: Naples to Palermo', '--json')).id, ids = {};
    orch('chat', 'reply', 'I compared the ferries and looked for a hotel near the port.', '--ticket', tid);
    const ask = (name, ...args) => { ids[name] = 'core:q:' + tid + ':' + JSON.parse(orch('ask', tid, ...args, '--json')).id; };
    const ideas = ['Show the ferry on a map', 'Add the weather', 'A packing list', 'Opening times of the museum', 'A page for the phone', 'Taxi prices', 'Words in Italian', 'A budget', 'Photos of the port', 'Where to eat', 'Swimming spots', 'The way back'];
    ask('numbers', 'Do these costs fit?', '--draft', 'What the trip costs', '--file', 'costs.json', '--then', 'I book with these numbers');
    ask('document', 'Is the plan right?', '--draft', 'Plan for the trip', '--file', 'trip-plan.md', '--then', 'I book in this order');
    ask('pictures', 'Is this the right page?', '--draft', 'The trip page', '--file', 'trip-new.png', '--then', 'I put the page online for you');
    ask('words', 'Use the new mail to guests?', '--draft', 'The mail to guests', '--before', 'mail-old.md', '--after', 'mail-new.md', '--then', 'I use it from tomorrow');
    ask('pair', 'Use the darker header?', '--draft', 'The header of the trip page', '--before', 'trip-old.png', '--after', 'trip-new.png', '--then', 'The page gets the new header');
    ask('ideas', 'Which ideas should I keep?', ...ideas.flatMap(x => ['--idea', x]));
    ask('choice', 'Which colour for the page?', '--choose', 'The colour of the trip page', '--option', 'A=Deep blue:trip-new.png', '--option', 'B=Sea green:trip-sea.png', '--suggest', 'B', '--then', 'I use it on every page');
    ask('question', 'Which ferry should I book?', '--option', 'Night ferry', '--option', 'Day ferry', '--recommend', 'Night ferry', '--because', 'You save one hotel night.', '--fact', 'The night ferry costs €148.');
    const n = Object.keys(ids).length;
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#home');
    await until(s => (s.review?.cards || []).filter(c => c.ticket === tid).length === n, 'the eight cards', 120);
    await open('#chat/' + tid);
    const chat = page.locator('.one-chat'), card = k => chat.locator(`.asked-card[data-key="asked-card-card-${ids[k]}"]`), text = k => card(k).innerText();
    const control = (k, name) => card(k).locator(`[data-key="live-ask-${name}"], [data-key="asked-card-${name}-${ids[k]}"]`);
    await card('question').waitFor({ timeout: 15000 });
    must(await chat.locator('.asked-card').count() === n, 'not every card stands in the chat: ' + await chat.locator('.asked-card').count());
    must(await chat.locator('.asked-card:not([data-state])').count() === 1 && !(await card('question').getAttribute('data-state')), 'not only the newest card stands open');
    must(!(await chat.locator('[data-live-ask] .live-pin').count()), 'the questions are asked a second time above the message box');
    must(/The night ferry costs €148/.test(await text('question')) && /You save one hotel night/.test(await text('question')) && /suggested/.test(await text('question')), 'the question does not say what decides it: ' + await text('question'));
    await shot('question');

    // every older card opens in place, and shows its thing
    const says = { choice: /Deep blue[^]*Use A[^]*Sea green[^]*Use B/, ideas: /Show the ferry on a map[^]*9 more[^]*Sort all 12/, pair: /Before[^]*After[^]*Use it[^]*Keep the old one/, words: /Your booking is confirmed[^]*Your table is booked[^]*Use the new words/,
      pictures: /Later[^]*Looks good/, document: /We take the night ferry[^]*Read it all/, numbers: /Ferry[^]*148 €/ };
    for (const k of Object.keys(says)) {
      await control(k, 'show').click();
      await control(k, 'show').waitFor({ state: 'detached' });
      must(says[k].test(await text(k)), 'the card "' + k + '" does not show its thing: ' + await text(k));
      must(await card(k).evaluate(c => c === document.activeElement), 'the keyboard is not on the card that opened: ' + k);
      await card(k).scrollIntoViewIfNeeded();
      await shot(k);
    }
    for (const size of [[1920, 1080], [1280, 800], [390, 844]]) {
      await page.setViewportSize({ width: size[0], height: size[1] });
      await page.waitForTimeout(200);
      const bad = await chat.evaluate((c, phone) => [...c.querySelectorAll('.asked-card')].flatMap(k => { const r = k.getBoundingClientRect(), out = [];
        for (const x of k.querySelectorAll('*')) { const b = x.getBoundingClientRect(); if (b.width && b.right > r.right + 1 && !x.closest('iframe')) out.push(x.className + ' is ' + Math.round(b.right - r.right) + ' px too wide'); }
        if (phone) for (const b of k.querySelectorAll('button, a')) { const h = b.getBoundingClientRect().height; if (h && h < 40) out.push(b.textContent + ' is ' + h + ' px high'); }
        return out; }).concat(document.documentElement.scrollWidth > innerWidth ? ['the page scrolls sideways'] : []), size[0] === 390);
      must(!bad.length, 'at ' + size[0] + ': ' + bad.slice(0, 6).join('; '));
    }
    await page.setViewportSize({ width: 1280, height: 800 });

    // the thing opens large
    await control('pictures', 'pic-0').click();
    await page.locator('dialog.review-viewer[open] img').waitFor();
    await page.keyboard.press('Escape');
    await control('document', 'doc').click();
    await page.locator('dialog.review-viewer[open]').getByText('The museum is closed on Mondays').waitFor();
    await page.keyboard.press('Escape');

    // Undo takes an answer back; then it goes and folds to one line
    const undo = () => page.getByRole('button', { name: /^Undo/ }).first();
    await control('question', 'option-0').click();
    must(/You answered: Night ferry/.test(await text('question')), 'the card does not fold at once');
    await undo().click();
    await control('question', 'option-0').waitFor();
    await act('review.answer', () => control('question', 'option-0').click(), { timeout: 20000 });
    await control('question', 'again').waitFor({ timeout: 20000 });
    must(/You answered: Night ferry[^]*Change/.test(await text('question')), 'the answered card is not one line with Change: ' + await text('question'));

    // Change opens it again in place; the new answer replaces the old one
    await control('question', 'again').click();
    await control('question', 'back').waitFor();
    await act('review.answer', () => control('question', 'option-1').click(), { timeout: 20000 });
    await until(s => (s.tickets || []).find(t => t.id === tid)?.questions?.some(q => q.answer === 'Day ferry'), 'the changed answer');
    await chat.getByText('You answered: Day ferry').waitFor({ timeout: 20000 });
    await shot('changed');

    // ideas: sort some of them, the rest waits
    await control('ideas', 'sort').click();
    must(await card('ideas').locator('.segmented').count() === 12, 'not every idea can be sorted');
    await control('ideas', 'idea-1-0').click();
    await control('ideas', 'idea-2-2').click();
    await shot('sorting');
    await act('review.answer', () => control('ideas', 'save').click(), { timeout: 20000 });
    await control('ideas', 'again').waitFor({ timeout: 20000 });
    must(/1 kept, 1 no, 10/.test(JSON.stringify(JSON.parse(orch('ticket', 'show', tid, '--json')))) || /kept/i.test(await text('ideas')), 'the sorting is not said: ' + await text('ideas'));

    // pictures: a look is over with its own word, and opens again
    await act('review.answer', () => control('pictures', 'done').click(), { timeout: 20000 });
    await control('pictures', 'again').waitFor({ timeout: 20000 });
    must(/You answered: Looks good[^]*Open again/.test(await text('pictures')), 'a card you looked at does not say Open again');
    await control('pictures', 'again').click();
    await card('pictures').locator('.asked-card-pic').waitFor();
    await control('pictures', 'back').click();

    // Later folds it, it still waits; a message below the open card: the box points back up
    await control('numbers', 'later').click();
    must(/Later. It still waits for you/.test(await text('numbers')), 'Later did not fold the card');
    await chat.locator('[data-live-msg-text]').fill('Is breakfast included?');
    await chat.locator('[data-key="one-send"]').click();
    await chat.locator('[data-key="asked-card-up"]').click({ timeout: 15000 });
    must(await page.evaluate(() => !!document.activeElement?.closest('.asked-card')), 'Show does not lead back to the card');
    await shot('further-up');

    // the same card on Review; answered there meanwhile, the chat says so and changes nothing
    const review = JSON.parse(orchAsPerson('review', 'list', '--json')), rows = review.cards || review;
    must(!rows.some(c => c.id === ids.question) && rows.some(c => c.id === ids.choice), 'Review does not agree with the chat');
    ask('late', 'Book the museum for Tuesday?', '--option', 'Yes', '--option', 'No');
    await control('late', 'option-0').waitFor({ timeout: 30000 });
    await page.route(/\/api\/state(\?.*)?$/, route => route.fulfill({ json: { unchanged: true } }));  // this page does not hear of the answer given elsewhere
    orchAsPerson('review', 'answer', tid, ids.late.split(':').pop(), '--verdict', 'ok', '--picked', 'No');
    await act('review.answer', () => control('late', 'option-0').click(), { refused: true, timeout: 20000 });
    await page.getByText(/answered already/).first().waitFor({ timeout: 20000 });
    await page.unroute(/\/api\/state(\?.*)?$/);
    await control('late', 'again').waitFor({ timeout: 30000 });
    must(/: No/.test(await text('late')), 'the answer from elsewhere does not show: ' + await text('late'));

    // a question that no longer matters: closed without an answer
    if (await control('words', 'show').count()) await control('words', 'show').click();
    await act('question.discard', () => control('words', 'discard').click());
    await card('words').waitFor({ state: 'detached', timeout: 20000 });

    await reload();
    await card('late').waitFor({ timeout: 15000 });
    must(await chat.locator('.asked-card[data-state=done]').count() >= 4, 'after a reload the answered cards are not lines');
    await shot('end');
  },
};
