// The chat comes along (ORCH-4701, the owner picked draft C): the Live panel opens at the right with the chat of the
// ticket on the page and changes with the page; words not sent yet or Pin keep it, then one line says what the page
// shows with Go to its chat; Other chats has the filter; closed it stays closed. On a phone the Chat button in the top
// bar opens the same chat over the whole screen. With pictures of each state at 1280, 1920 and 390.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };

module.exports = {
  name: 'The chat comes along: follows the page, waits for unsent words, pin, other chats, phone',
  covers: ['page:ticket'],
  async run({ page, open, must, orch, python, shot }) {
    const made = [['Plan the autumn newsletter', 'The draft has four parts. Which photo goes on top?'], ['Order new shop posters', 'Two offers are in, the cheaper one needs ten days.']]
      .map(([title, text]) => ({ title, text, id: idOf(orch('ticket', 'new', title)) }));
    must(made.every(m => m.id), 'the tickets were not made');
    const [a, b] = made;
    for (const m of made) python('import sys; from pathlib import Path; from orch import tickets\n' +
      'tickets.apply_op(Path.cwd(), sys.argv[1], lambda t: tickets.add_history(t, "agent:helper", sys.argv[2], None, chat=True), by="agent:helper")', m.id, m.text);
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json(), into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(x => x.name !== LIVE.name), LIVE];
      route.fulfill({ response: res, json: st });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, async route => {
      const r = await route.fetch();
      if (r.status() !== 200) return route.fulfill({ response: r });
      const d = await r.json();
      d.sessions = [...(d.sessions || []).filter(x => x && !made.some(m => m.id === x.id)), ...made.map(m => ({ id: m.id, key: '', title: m.title, kind: null, name: null,
        pinned: false, parent: null, small: [], status: 'idle', word: 'Idle', detail: '', waiting_on: [], question: null, tool: 'Helper', model: 'Opus', mode: 'live', opened_at: null,
        open_seconds: 600, idle_seconds: 60, closes_in_seconds: null, last_at: null, lines: [], open: true, running: true }))];
      route.fulfill({ response: r, json: d });
    });
    await page.setViewportSize({ width: 1280, height: 800 });
    await open('#home');
    await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.startsWith('orch.live.')).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
    await page.reload();
    const panel = page.locator('#live-dock .live-panel'), say = page.locator('[data-key="chat-follow"] .chat-along-say');
    const go = async m => { await page.evaluate(h => { location.hash = h; }, '#ticket/' + m.id); await page.locator('main h1', { hasText: m.title }).first().waitFor({ timeout: 15000 }); };
    const shows = (m, why) => panel.locator(`.live-pane[data-session="${m.id}"]`, { hasText: m.text }).waitFor({ timeout: 15000 }).catch(() => { throw new Error(why); });

    await go(a);
    await shows(a, 'the panel did not open with the ticket\'s chat');
    must(await panel.getAttribute('data-mode') === 'right', 'the panel is not at the right');
    must(await say.innerText() === 'Follows this page', 'the panel does not say it follows the page');
    must(!(await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth)), 'the page scrolls sideways beside the panel');
    await shot('follows', panel);
    await go(b);
    await shows(b, 'the chat did not come along to the second ticket');

    // words not sent yet: the chat stays and says what the page shows
    await panel.locator('[data-live-msg-text]').fill('Please ask for a faster');
    await go(a);
    await page.locator('[data-key="chat-follow-go"]').waitFor({ timeout: 10000 });
    await shows(b, 'the chat left while words were not sent');
    must(/^You are looking at /.test(await say.innerText()), 'the panel does not say what the page shows');
    must(await panel.locator('[data-live-msg-text]').inputValue() === 'Please ask for a faster', 'the unsent words are gone');
    await shot('unsent-words', panel);
    await page.locator('[data-key="chat-follow-go"]').click();
    await shows(a, 'Go to its chat did not open the page\'s chat');
    must(await say.innerText() === 'Follows this page', 'after Go to its chat it does not follow again');

    // pinned: the same, until Unpin
    await page.locator('[data-key="chat-follow-pin"]').click();
    await page.locator('[data-key="chat-follow"]', { hasText: 'Pinned' }).waitFor({ timeout: 10000 });
    await go(b);
    await page.locator('[data-key="chat-follow-go"]').waitFor({ timeout: 10000 });
    await shows(a, 'a pinned chat left with the page');
    await page.locator('[data-key="chat-follow-pin"]').click();
    await shows(b, 'after Unpin the chat does not follow the page');

    // the other chats, with the filter
    await page.locator('[data-key="chat-follow-list"]').click();
    const menu = page.locator('[data-key="chat-follow-menu"]');
    await menu.waitFor();
    must((await menu.locator('[data-chat-filter]').allInnerTexts()).join() === 'All,Working,Tickets,Spaces', 'the filter does not have its four choices');
    await menu.locator('[data-chat-filter="tickets"]').click();
    await menu.locator(`[data-key="chat-pick-${a.id}"]`).waitFor({ timeout: 10000 });
    await shot('other-chats', menu);
    if (!await menu.count()) await page.locator('[data-key="chat-follow-list"]').click();  // the picture at phone width put the menu away
    await menu.locator(`[data-key="chat-pick-${a.id}"]`).click();
    await shows(a, 'a chat from the list did not open');
    must(/^You are looking at /.test(await say.innerText()), 'another chat than the page\'s does not say so');

    // closed by the person: it stays closed on the next page
    await panel.locator('[data-key="live-close"]').click();
    await panel.waitFor({ state: 'detached', timeout: 10000 });
    await go(a);
    await page.waitForTimeout(800);
    must(!(await panel.count()), 'the closed panel opened by itself');

    // Ticket chat on the ticket page opens the panel again, with the cursor in its box; @ lists tickets and files
    await page.locator('[data-key="ticket-open-chat"]').click();
    await shows(a, 'Ticket chat did not open the panel');
    const words = panel.locator('[data-live-msg-text]');
    await words.click();
    await words.pressSequentially('See @shop');
    const pick = panel.locator('[role="option"]', { hasText: b.title });
    await pick.waitFor({ timeout: 10000 });
    await shot('at-list', panel);
    await pick.click();
    must(!/@shop$/.test(await words.inputValue()) && (await words.inputValue()).startsWith('See '), 'the pick did not go into the words: ' + await words.inputValue());
    await words.fill('');

    // the Chat page: the same filter over its list, the same words in the ticket's chat
    await words.fill('One draft everywhere');
    await open('#chat/' + a.id);
    await page.locator('.chat-page [data-one-chat]', { hasText: a.text }).waitFor({ timeout: 15000 });
    await panel.waitFor({ state: 'detached', timeout: 10000 }).catch(() => { throw new Error('the same chat stands twice on the Chat page'); });
    must(await page.locator('.chat-page [data-live-msg-text]').inputValue() === 'One draft everywhere', 'the words typed in the panel are not on the Chat page');
    await page.locator('.chat-page [data-live-msg-text]').fill('');
    await page.locator('.chat-list [data-chat-filter="spaces"]').click();
    await page.locator('.chat-list').getByText('No chats here.').waitFor({ timeout: 10000 });
    await page.locator('.chat-list [data-chat-filter="tickets"]').click();
    await page.locator('.chat-list .chat-list-row', { hasText: a.title }).waitFor({ timeout: 10000 });
    await shot('chat-page-filter', page.locator('.chat-page'));
    await page.locator('.chat-list [data-chat-filter="all"]').click();
    await go(a);
    await shows(a, 'the panel did not come back after the Chat page');

    // Review: the chat comes along with the card, and the card alone asks the question
    orch('ask', b.id, 'Which shop makes the posters?', '--option', 'The cheaper one', '--option', 'The faster one', '--recommend', 'The cheaper one');
    await open('#review?card=' + encodeURIComponent('core:q:' + b.id + ':q1'));
    await page.locator('.swipe-card:not(.under):not(.under2)', { hasText: 'Which shop makes the posters?' }).waitFor({ timeout: 20000 });
    await shows(b, 'the chat did not come along to the card on Review');
    await panel.locator('[data-key="one-answer-on-card"]').waitFor({ timeout: 10000 });
    must(!(await panel.locator('.live-pin').count()), 'the question is asked twice on Review');
    await shot('review', panel);
    await panel.locator('[data-live-msg-text]').fill('');  // the words from before still wait there: they would hold the chat
    await open('#ticket/' + a.id);
    await shows(a, 'the chat did not come back to the ticket');

    // a phone: Chat in the top bar opens the page's chat over the whole screen
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('#open-agent').click();
    await shows(a, 'Chat on the phone did not open the ticket\'s chat');
    must(await panel.getAttribute('data-mode') === 'full', 'the chat on the phone is not over the whole screen');
    await shot('phone', panel);
    await page.setViewportSize({ width: 1280, height: 800 });
  },
};
