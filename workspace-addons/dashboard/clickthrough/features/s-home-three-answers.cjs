// ORCH-4890 (owner picked A): a plain question with up to three short answers is answered on Home with one click and
// can be undone for 5 s; long answers, and a question about money, keep Open to decide and open their Review card.
module.exports = {
  name: 'Home: three short answers in the row, Undo, the rest opens first',
  covers: ['page:home', 'answer'],
  async run({ page, open, reload, must, orch, orchAsPerson, act, until, shot }) {
    // every other open question is answered or taken back first, so Needs you shows what this walk makes
    for (const t of JSON.parse(orch('ticket', 'list', '--json'))) {
      for (const q of t.questions || []) {
        if (q.answer != null) continue;
        try { orchAsPerson('answer', t.id, q.id, q.recommended || (q.options || [])[0] || 'OK'); }
        catch (_) { try { orch('ask', t.id, 'Not needed for this click-through.', '--take-back', q.id); } catch (_e) { /* a card stays */ } }
      }
    }
    const ask = (title, question, options, recommend) => {
      const id = JSON.parse(orch('ticket', 'new', title, '--json')).id;
      orch('ask', id, question, ...options.flatMap(o => ['--option', o]), '--recommend', recommend);
      return id;
    };
    const hotel = ask('Answers walk: book the hotel rooms', 'Which hotel do we book for the fair?', ['Hotel Seeblick', 'Hotel Bahnhof', 'Decide in January'], 'Hotel Seeblick');
    const long = ask('Answers walk: set up the stand', 'How do we build the stand?',
      ['One long table at the front with the samples on it', 'Two small tables with a screen between them'], 'Two small tables with a screen between them');
    const money = ask('Answers walk: photos for the flyer', 'Buy the stock photos?', ['Yes', 'No'], 'No');

    await open('#home');
    await until(s => [hotel, long, money].every(id => (s.needs || []).some(n => n.ticket === id)), 'the three questions in the page state');
    await reload();
    const row = id => page.locator(`[data-key="needs-card"] [data-need-row="core:q:${id}:q1"]`);
    for (const id of [hotel, long, money]) await row(id).waitFor({ timeout: 15000 });
    const names = () => row(hotel).getByRole('button').allInnerTexts().then(list => list.map(x => x.replace(/\s+/g, ' ').trim()));
    const three = ['Hotel Seeblick Suggested', 'Hotel Bahnhof', 'Decide in January'];
    must(JSON.stringify(await names()) === JSON.stringify(three), 'the row does not offer the three answers: ' + await names());
    for (const [id, what] of [[long, 'long answers'], [money, 'a question about money']]) {
      must(await row(id).getByRole('button').count() === 0 && await row(id).getByRole('link', { name: 'Open to decide' }).count() === 1, what + ' can be answered without opening it');
    }
    // the question stays readable beside its answers, and nothing runs past the edge
    for (const [width, height] of [[1920, 1080], [1280, 800], [800, 900], [390, 844], [320, 700]]) {
      await page.setViewportSize({ width, height });
      await open('#home');
      await row(hotel).getByRole('button').first().waitFor();
      const fit = await row(hotel).evaluate(r => ({
        over: [...r.querySelectorAll('button')].filter(b => b.getBoundingClientRect().right > r.getBoundingClientRect().right + 1).length,
        words: r.querySelector('.short-title').getBoundingClientRect().width, page: document.documentElement.scrollWidth - innerWidth,
        cut: r.querySelector('.short-title').scrollHeight - r.querySelector('.short-title').clientHeight }));
      must(!fit.over && fit.page <= 1 && fit.words >= 120 && fit.cut <= 1, `at ${width} the row does not fit: ` + JSON.stringify(fit));
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#home');
    await row(hotel).getByRole('button').first().waitFor();
    await shot('home');  // at 1280, 1920 and 390

    // Undo within the 5 s: nothing is sent and the answers are back
    await row(hotel).getByRole('button', { name: 'Hotel Bahnhof' }).click();
    const undo = row(hotel).getByRole('button', { name: /^Undo/ });
    await undo.waitFor({ timeout: 5000 });
    await shot('home-undo');
    await undo.click();
    await row(hotel).getByRole('button', { name: 'Hotel Bahnhof' }).waitFor({ timeout: 5000 });
    must(JSON.stringify(await names()) === JSON.stringify(three), 'the answers are not back after Undo: ' + await names());
    must(!JSON.parse(orch('ticket', 'show', hotel, '--json')).questions[0].answer, 'an answer was sent although it was undone');

    // one click, left alone: the answer is on the ticket and the row stays gone after a reload
    await act('answer', () => row(hotel).getByRole('button', { name: 'Decide in January' }).click());
    await until(s => (s.tickets || []).some(t => t.id === hotel && (t.questions || []).some(q => q.id === 'q1' && q.answer === 'Decide in January')), 'the answer on the ticket');
    await reload();
    await row(long).waitFor();
    must(await row(hotel).count() === 0, 'the answered question is still on Home after a reload');

    // the long one opens on its Review card
    await row(long).getByRole('link', { name: 'Open to decide' }).click();
    await page.waitForFunction(() => location.hash.startsWith('#review?card='), null, { timeout: 10000 });
    for (const id of [long, money]) orchAsPerson('answer', id, 'q1', id === long ? 'Two small tables with a screen between them' : 'No');
  },
};
