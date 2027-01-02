// Live work in the Chat (ORCH-4586, draft E of ORCH-4569): a person asks the helper, the helper's steps show one by
// one above where its answer comes ("Working · N s", Watch live, the slim live line with Stop), the helper's OK card
// in the chat is answered with Allow once (the screen's digest goes back), a step opens to show its command; when the answer comes the steps fold to "Worked for N s · N steps" and open again on a click. The
// person runs a command from the + menu (command mode, Escape goes back) and sees what it printed in the chat, then
// opens the helper's terminal beside the chat. No helper runs here: the helper's conversation (GET /api/talk) and its
// "working" (state.chat.running) are stand-ins; the answer is written with `orch chat reply`.
module.exports = {
  name: 'Chat: live steps fold to Worked for, live line with Stop, run a command in the chat, terminal beside it',
  covers: ['run.interrupt'],
  async run({ page, open, reload, act, must, orch, python, until, shot }) {
    const words = 'Is the sign-up form ready for Thursday?';
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page textarea[data-thread]').fill(words);
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    const state = await until(s => (s.chat?.chats || []).some(c => c.title === words), 'the new chat');
    const cid = state.chat.chats.find(c => c.title === words).id, tid = state.chat.ticket;

    // the helper at work: three steps after your message, the last one still running a command (a tenth of a second
    // stands for a second here, so the answer that comes later is after every step)
    const said = (state.chat.messages || []).find(m => m.text === words), t0 = Date.parse(said.at) + 100;
    const iso = s => new Date(t0 + s * 100).toISOString();
    let answered = false;
    const steps = () => [
      { id: 's1', at: iso(0), end: iso(4), state: 'ok', words: 'Read signup.js' },
      { id: 's2', at: iso(4), end: iso(10), state: 'ok', words: 'Edited signup.js', plus: 1, minus: 1 },
      { id: 's3', at: iso(10), ...(answered ? { end: iso(13) } : {}), state: answered ? 'ok' : 'running', words: 'Ran npm test', cmd: 'npm test -- signup', out: '2 passed in 3.1 s' },
    ];
    await page.route('**/api/talk/**', route => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify({ available: true, more: false, turns: [{ w: 'h', text: '', at: iso(0), steps: steps(), ...(answered ? {} : { working: true }) }] }) }));
    await page.route('**/api/state**', async route => {
      const res = await route.fetch();
      let body = await res.text();
      try { const s = JSON.parse(body); if (s?.chat && !answered) { s.chat.running = true; body = JSON.stringify(s); } } catch { /* not a state */ }
      await route.fulfill({ response: res, body });
    });
    await open('#chat/' + cid);
    await reload();
    const work = page.locator('.chat-page .work[data-key="cw-live"], .chat-page .work[data-state="live"]').first();
    await work.waitFor();
    must((await work.innerText()).includes('Working'), 'the live work does not say Working');
    must((await work.locator('.work-step').count()) === 3, 'the live work does not show the three steps');
    must(await work.locator('[data-clw="watch"]').isVisible(), 'Watch live is missing while the helper works');
    const line = page.locator('.chat-page .chat-liveline');
    must((await line.innerText()).includes('Ran npm test'), 'the live line does not say what the helper does now');
    must(await line.locator('[data-clw="term"]').isVisible(), 'the live line has no Open terminal while a command runs');
    // the helper asks for your OK on a command: the OK card in the chat, Allow once answers it (checked against the
    // screen it was asked on: the digest goes back)
    let asked = true, answer = null;
    await page.route('**/api/term/confirm**', route => {
      if (route.request().method() === 'POST') { answer = route.request().postDataJSON(); asked = false; return route.fulfill({ status: 200, contentType: 'application/json', body: '{"ok":true}' }); }
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ prompt: asked ? { command: 'npm run test:form', reason: 'One test message from the form', digest: 'd4586', yes: '1', no: '3' } : null }) });
    });
    const okCard = page.locator('.chat-page [data-clw-ok]');
    await okCard.locator('[data-key="live-ok-allow"]').waitFor({ timeout: 15000 });
    must((await okCard.innerText()).includes('Helper asks to run a command'), 'the OK card does not say what the helper asks');
    must((await okCard.innerText()).includes('npm run test:form'), 'the OK card does not show the command');
    await shot('ok-card', okCard);
    await okCard.locator('[data-key="live-ok-allow"]').click();
    await page.waitForFunction(() => !document.querySelector('.chat-page [data-clw-ok]'), null, { timeout: 15000 });
    must(answer && answer.answer === 'yes' && answer.digest === 'd4586' && answer.ticket === tid, 'Allow once did not answer the question it was shown');
    await work.locator('[data-clw="step"]').last().click();
    must((await work.locator('.work-step-d').innerText()).includes('npm test -- signup'), 'a step does not open to show its command');
    await shot('work-live', work);
    // Stop: the helper is a stand-in here, so orch says no helper runs (the click and the answer are what count)
    await act('run.interrupt', () => line.locator('[data-clw="stop"]').click(), { refused: true });
    const toast = page.locator('.ui-toast').filter({ hasText: 'nothing to stop' });
    await toast.waitFor({ timeout: 5000 }).catch(() => {});
    await shot('stop-nothing-runs', null, [[1280, 800], [390, 844]]);
    must(await toast.count() === 1, 'Stop does not say in whole words that nothing runs: ' + (await page.locator('.ui-toast').allInnerTexts()).join(' | '));

    // ORCH-7021: the answer shows line by line while the helper writes it, and the saved message takes its place
    const write = code => python('import sys\nfrom pathlib import Path\nfrom orch import livewords\nroot, tid, mid = Path.cwd(), sys.argv[1], sys.argv[2]\n' + code, tid, said.id);
    const live = page.locator('.chat-page [data-message-id="live-words"]');
    write('livewords.begin(root, tid, "r_standin1", [{"id": "p_" + mid[2:], "by": "human:me"}])\nlivewords.piece(root, tid, "r_standin1", {"message_id": "a", "index": 0, "delta": "Yes, it is ready.\\n", "final": False})');
    await live.filter({ hasText: 'Yes, it is ready.' }).waitFor({ timeout: 15000 });
    write('livewords.piece(root, tid, "r_standin1", {"message_id": "a", "index": 1, "delta": "Both tests pass.", "final": True})');
    await live.filter({ hasText: 'Both tests pass.' }).waitFor({ timeout: 15000 });
    must(!/writing…/.test(await page.locator('.chat-page .chat-log').innerText()), 'the chat still says that the helper is writing');
    await shot('words-live', live);

    // the answer comes: the steps fold to one line, a click opens them again
    answered = true;
    orch('chat', 'reply', 'Yes, it is ready. Both tests pass.');
    const done = page.locator('.chat-page .chat-answer .work[data-state="done"]');
    await done.waitFor({ timeout: 30000 });
    must(/Worked for \d+ s · 3 steps/.test(await done.innerText()), 'the steps did not fold to "Worked for N s · 3 steps"');
    must(!(await done.locator('.work-step').count()), 'the folded work still shows its steps');
    must(!(await line.count()), 'the live line stays after the answer');
    must(!(await live.count()), 'the live words stay beside the saved answer');
    must((await page.locator('.chat-page .chat-log').innerText()).split('Both tests pass.').length === 2, 'the answer stands twice');
    await shot('work-done', done);
    await done.locator('[data-clw="fold"]').click();
    must((await done.locator('.work-step').count()) === 3, 'a click does not open the folded steps');
    await shot('work-open', done);

    // a command of your own from the + menu, what it printed in the chat
    await page.locator('.chat-page [data-key="hc-plus"] > summary').click();
    await page.locator('.chat-page [data-clw="cmd"]').click();
    const field = page.locator('.chat-page textarea[data-thread]');
    must((await page.locator('.chat-page [data-clw-hint]').innerText()).includes('Enter runs it'), 'command mode does not say how it runs');
    await field.press('Escape');
    must(!(await page.locator('.chat-page [data-clw-hint]').count()), 'Escape does not leave command mode');
    await page.locator('.chat-page [data-key="hc-plus"] > summary').click();
    await page.locator('.chat-page [data-clw="cmd"]').click();
    await field.fill('echo hello from the chat');
    await shot('command-mode');
    await act('run.local', () => field.press('Enter'));
    const out = page.locator('.chat-page .chat-run');
    await out.waitFor({ timeout: 30000 });
    await page.waitForFunction(() => /hello from the chat/.test(document.querySelector('.chat-page .chat-run .chat-run-b')?.innerText.split('\n').slice(1).join('\n') || ''), null, { timeout: 30000 });
    await page.waitForFunction(() => /Done/.test(document.querySelector('.chat-page .chat-run .chat-run-f')?.innerText || ''), null, { timeout: 30000 });

    await shot('command-done', out);
    // the helper's terminal beside the chat, closed with ×
    await out.locator('[data-clw="term"]').click();
    const term = page.locator('.chat-page .chat-term');
    await term.waitFor();
    must((await term.innerText()).includes('You watch'), 'the terminal does not say it is for watching');
    await shot('terminal');
    if (!(await term.count())) await out.locator('[data-clw="term"]').click();
    must(!!tid, 'the chat has no ticket for its terminal');
    await term.locator('.chat-term-x').click();
    must(!(await term.count()), 'the terminal does not close');
  },
};
