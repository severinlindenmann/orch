// ORCH-7039: what only the person can do, and where a helper is stuck, in the ticket's chat. Run it and Put it live need
// one plain step after the button and go once: words in the chat, a double click and a press after an answer given on
// Review never do them. Undo stands only on a setting orch can put back. Try it yourself is a list to tick; a helper that
// stopped says so in the chat with its ways on.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Ticket chat: Put it live, Run it with Undo, Try it yourself and Blocked',
  covers: ['page:chat', 'review.answer', 'card.run', 'card.undo'],
  async run({ page, open, reload, act, must, orch, orchAsPerson, until, shot, workspace }) {
    const KEY = 'workflow.reviewer_look', setting = () => { const got = JSON.parse(orchAsPerson('config', 'get', KEY, '--json')), v = got && typeof got === 'object' ? got[KEY] : got; return v === true || v === 'on'; };
    const sent = op => { const seen = []; page.on('request', r => { if (r.method() === 'POST' && (r.postData() || '').includes('"' + op + '"')) seen.push(r.url()); }); return seen; };
    const ran = sent('card.run'), answers = sent('review.answer');
    const tid = JSON.parse(orch('ticket', 'new', 'Trip page: put it online', '--json')).id, ids = {};
    orch('chat', 'reply', 'The trip page is ready.', '--ticket', tid);
    const ask = (name, ...args) => { ids[name] = 'core:q:' + tid + ':' + JSON.parse(orch('ask', tid, ...args, '--json')).id; };
    ask('hands', 'Check the disk?', '--run', 'df -h');
    ask('tries', 'Please try the card reader once.', '--try', 'Switch the reader on', '--try', 'Hold a card to it', '--try', 'Look for the green light', '--why', 'I cannot reach the reader from here.');
    ask('run', 'Turn on the second look?', '--run', 'orch config set ' + KEY + ' on', '--option', 'Leave it off for now');
    ask('merge', 'Merge the lunch menu change?', '--link', 'Lunch menu change', '--open', 'https://github.com/standin/lunch/pull/7', '--merge', '--then', 'The new menu shows on the page');
    ask('live', 'Put the trip page online?', '--link', 'The trip page', '--open', 'https://example.com/trip', '--then', 'I publish it and send you the address');
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#home');
    await until(s => (s.review?.cards || []).filter(c => c.ticket === tid).length === 5, 'the five cards', 120);
    await open('#chat/' + tid);
    const chat = page.locator('.one-chat'), card = k => chat.locator(`.asked-card[data-key="asked-card-card-${ids[k]}"]`), text = k => card(k).innerText();
    const control = (k, name) => card(k).locator(`[data-key="asked-card-${name}-${ids[k]}"]`);
    const show = async k => { if (await control(k, 'show').count()) await control(k, 'show').click(); await control(k, 'show').waitFor({ state: 'detached' }); };
    await card('live').waitFor({ timeout: 15000 });
    must(await chat.locator('.asked-card').count() === 5, 'not every card stands in the chat: ' + await chat.locator('.asked-card').count());
    must(!(await chat.locator('[data-live-ask] .live-pin').count()), 'they are asked a second time above the message box');

    // Put it live: the act in the button, what Undo can do, one step; nothing goes before it
    must(/only you can/.test(await text('live')) && /Undo[^]*Not possible here/.test(await text('live')), 'the card does not say it is real: ' + await text('live'));
    must(await control('live', 'act').innerText() === 'Put it live', 'the button does not name the act');
    await shot('live');
    const before = (await control('live', 'act').boundingBox()).y;
    await control('live', 'act').click();
    await control('live', 'now').waitFor();
    must(Math.abs((await control('live', 'act').boundingBox()).y - before) < 3, 'the buttons move under a second click');
    must(await page.evaluate(() => document.activeElement?.textContent === 'Not yet'), 'the keyboard is not on Not yet: ' + await page.evaluate(() => document.activeElement?.outerHTML.slice(0, 120)));
    await page.keyboard.press('Enter');
    await control('live', 'now').waitFor({ state: 'detached' });
    await control('live', 'act').dblclick();
    await control('live', 'now').waitFor();
    must(await page.evaluate(() => !/now/.test(document.activeElement?.textContent || '') || document.activeElement.matches('.asked-card')), 'the keyboard is on the real step after a double click');
    must(!answers.length, 'a double click put it live');
    await shot('live-step');
    await control('live', 'not-yet').click();
    await control('live', 'now').waitFor({ state: 'detached' });
    // words in the chat are a message, never the yes
    for (const words of ['yes', 'Put it live now']) { await chat.locator('[data-live-msg-text]').fill(words); await chat.locator('[data-key="one-send"]').click(); await chat.getByText(words, { exact: true }).last().waitFor({ timeout: 15000 }); await until(s => s.runs?.[tid]?.running === true, 'the helper that hears the message'); }
    must(JSON.parse(orch('ticket', 'show', tid, '--json')).questions.every(q => q.answer == null), 'written words answered a card');
    must(!answers.length && !ran.length, 'written words pressed a real act');

    // Run it: what it changes, whether it can be undone, one step, once; then Undo with a step of its own
    await show('run');
    must(/What it changes[^]*second look/.test(await text('run')) && /Possible afterwards/.test(await text('run')), 'Run it does not say what it does: ' + await text('run'));
    await control('run', 'act').click();
    await control('run', 'now').waitFor();
    await card('run').scrollIntoViewIfNeeded();
    await shot('run-step');
    await page.waitForTimeout(700);
    await act('card.run', () => control('run', 'now').dblclick());
    await control('run', 'act').filter({ hasText: 'Undo' }).waitFor({ timeout: 30000 });
    must(ran.length === 1, 'the command was sent ' + ran.length + ' times');
    must(setting(), 'the setting is not on after Run it now');
    await control('run', 'act').click();
    must(/real step/.test(await text('run')), 'Undo has no step of its own: ' + await text('run'));
    must(setting(), 'Undo went with its first click');
    await shot('undo-step');
    await page.waitForTimeout(700);
    await act('card.undo', () => control('run', 'now').click());
    await card('run').getByText('You ran it, then took it back').waitFor({ timeout: 30000 });
    must(!setting(), 'the setting is still on after Undo');
    must(!(await control('run', 'act').count()), 'Undo is offered twice');

    // Try it yourself: a list to tick; It does not work asks what went wrong
    await show('tries');
    await control('tries', 'tick-0').check();
    await control('tries', 'tick-1').check();
    await control('tries', 'no').click();
    await control('tries', 'text').fill('the light stays red');
    must(await control('tries', 'tick-1').isChecked(), 'the ticks are gone');
    await card('tries').scrollIntoViewIfNeeded();
    await shot('tries');
    await act('review.answer', () => control('tries', 'send').click(), { timeout: 20000 });
    await until(s => JSON.stringify((s.tickets || []).find(t => t.id === tid)?.questions || []).includes('the light stays red'), 'what went wrong on the ticket');
    must(/Steps 1, 2 of 3 went well/.test(orch('ticket', 'show', tid, '--json')), 'the helper does not hear which steps went well');

    // a command orch did not check keeps its own terminal card, never a Run it button
    await show('hands');
    must(await card('hands').locator('.run-card').count() === 1 && !(await control('hands', 'act').count()), 'a command orch did not check has Run it');
    await shot('hands');

    for (const size of [[1920, 1080], [1280, 800], [390, 844]]) {
      await page.setViewportSize({ width: size[0], height: size[1] });
      await show('merge'); await show('live');
      if (await control('live', 'act').isEnabled()) await control('live', 'act').click();
      await page.waitForTimeout(200);
      const bad = await chat.evaluate((c, phone) => [...c.querySelectorAll('.asked-card')].flatMap(k => { const r = k.getBoundingClientRect(), out = [];
        for (const x of k.querySelectorAll('*')) { const b = x.getBoundingClientRect(); if (b.width && b.right > r.right + 1 && !x.closest('pre, .xterm')) out.push(x.className + ' is ' + Math.round(b.right - r.right) + ' px too wide'); }
        if (phone) for (const b of k.querySelectorAll('button, a, label')) { const h = b.getBoundingClientRect().height; if (h && h < 40) out.push(b.textContent + ' is ' + h + ' px high'); }
        return out; }).concat(document.documentElement.scrollWidth > innerWidth ? ['the page scrolls sideways'] : []), size[0] === 390);
      must(!bad.length, 'at ' + size[0] + ': ' + bad.slice(0, 6).join('; '));
      await card('live').scrollIntoViewIfNeeded();
      await shot('size-' + size[0]);
    }
    await page.setViewportSize({ width: 1280, height: 800 });

    // answered on Review meanwhile: the press here is refused, nothing goes twice
    await page.route(/\/api\/state(\?.*)?$/, route => route.fulfill({ json: { unchanged: true } }));  // this page does not hear of it
    orchAsPerson('review', 'answer', tid, ids.live.split(':').pop(), '--verdict', 'no');
    await act('review.answer', () => control('live', 'now').click(), { refused: true, timeout: 20000 });
    await page.getByText(/answered already/).first().waitFor({ timeout: 20000 });
    await page.unroute(/\/api\/state(\?.*)?$/);
    const q = JSON.parse(orch('ticket', 'show', tid, '--json')).questions.find(x => x.id === ids.live.split(':').pop());
    must(q.decision?.action !== 'use' && q.answer !== 'Looks good', 'the late yes replaced the answer: ' + JSON.stringify(q));

    // the merge goes once, with its step
    await show('merge');
    await control('merge', 'act').click();
    await page.waitForTimeout(700);
    await shot('merge-step');
    await act('review.answer', () => control('merge', 'now').click(), { timeout: 30000 });
    await until(s => (s.tickets || []).find(t => t.id === tid)?.questions?.find(x => x.id === ids.merge.split(':').pop())?.answer != null, 'the merge answered', 60);

    // a helper that stopped: the chat says so, with its ways on; the line above the message box does not say it again
    const stopped = JSON.parse(orchAsPerson('ticket', 'new', 'Write the trip report', '--json')).id;
    orchAsPerson('check', 'add', stopped, 'Collect the receipts');
    await open('#ticket/' + stopped);
    await act('run.start', () => page.getByRole('button', { name: 'Start helper', exact: true }).click());
    await until(s => s.runs?.[stopped]?.running === true, 'the helper running');
    await until(s => s.runs?.[stopped]?.running !== true && (s.tickets || []).find(t => t.id === stopped)?.status === 'ready', 'the helper gone', 90);
    const file = path.join(workspace, '.orch', 'tickets', stopped + '.json'), t = JSON.parse(fs.readFileSync(file, 'utf8'));
    fs.writeFileSync(file, JSON.stringify({ ...t, updated_at: new Date(Date.now() - 120000).toISOString().replace(/\.\d+Z$/, 'Z') }, null, 2) + '\n');
    await until(s => (s.needs || []).some(r => r.kind === 'helper:gone' && r.ticket === stopped), 'the stopped work');
    await open('#chat/' + stopped);
    const blocked = chat.locator('.asked-card[data-kind=blocked]');
    await blocked.waitFor({ timeout: 20000 });
    must(/Blocked/.test(await blocked.innerText()) && await blocked.locator('[data-key*="way-"]').count() >= 1, 'Blocked has no way on: ' + await blocked.innerText());
    must(!(await chat.locator('[data-live-idle]:visible').count()), 'the stop is said twice');
    await shot('blocked');
    await blocked.getByRole('button', { name: 'Say what to try' }).click();
    must(await page.evaluate(() => document.activeElement?.matches('[data-live-msg-text]')), 'Say what to try does not lead to the message box');
    await reload();
    await blocked.waitFor({ timeout: 20000 });
  },
};
