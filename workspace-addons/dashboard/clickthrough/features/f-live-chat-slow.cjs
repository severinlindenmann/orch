// Live chat on a slow connection (ORCH-3977). The whole page runs throttled (latency and a thin line, as a bad mobile
// connection) and each read of the helper's conversation takes long on top. A ticket's pane shows Chat; the person
// switches to Terminal, the helper says something new meanwhile, and back on Chat the new message is there at once
// (it was read on in the background, not only after the switch). Text selected in the chat to copy stays selected
// while the helper's newest message changes. On the Chat page a Send on the same slow line shows Sending at once,
// with the box empty, and the message lands in the thread.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const TALK_SLOW = 1500;  // ms each conversation read takes on top of the throttled line

module.exports = {
  name: 'Live chat on a slow connection: Chat is current after Terminal, a selection stays, Send shows Sending',
  covers: ['chat.say'],
  async run({ page, open, act, must, orch, python, shot }) {
    const tid = idOf(orch('ticket', 'new', 'Make the footer links bigger'));
    must(tid, 'no ticket was made');
    python(`
import sys
from pathlib import Path
from orch import adapters, runs, tickets
tickets.record_session(Path.cwd(), sys.argv[1], adapters.chosen(Path.cwd()), "ct-slow-0001", runs.host())
`, tid);
    // the helper's conversation as the server would read it from its saved session; it grows during the test
    const at = s => new Date(Date.now() - s * 1000).toISOString();
    const turns = [{ w: 'y', text: 'Make the footer links bigger', at: at(120) },
      { w: 'h', text: 'I am looking at the footer now.', at: at(110) }];
    const reads = [];
    await page.route(new RegExp('/api/talk/' + tid + '$'), async route => {
      reads.push(Date.now());
      await new Promise(r => setTimeout(r, TALK_SLOW));
      route.fulfill({ contentType: 'application/json', body: JSON.stringify({ available: true, turns, more: false }) });
    });
    // the live layer shows with the live-session add-on on (as f-stopped-chat.cjs: the page's state is told so)
    const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
      description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
      dashboard: { label: 'Focus', icon: 'target', order: 20 } };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== live.name), live];
      route.fulfill({ response: res, json: st });
    });
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    await open('#home');
    // a slow line from here on: 300 ms each way and about 0.5 Mbit/s (Chromium's own network throttling)
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Network.enable');
    await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 300, downloadThroughput: 64 * 1024, uploadThroughput: 32 * 1024 });
    try {
      await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 20000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
      const pane = page.locator('#live-dock .live-pane').first();
      const chat = pane.locator('[data-live-chat]');
      await chat.getByText('I am looking at the footer now.').waitFor({ timeout: 20000 });

      // Terminal; the helper says something new; Chat again: the new message is there at once
      await pane.locator('.live-view [data-live-view="term"]').click();
      await page.waitForFunction(() => document.querySelector('#live-dock [data-live-chat]')?.hidden === true, null, { timeout: 5000 });
      const switched = Date.now();
      turns.push({ w: 'h', text: 'The footer links are 18 px now. Look at the menu page.', at: at(0) });
      // the conversation is read on while the terminal shows (each read takes TALK_SLOW plus the slow line)
      for (let i = 0; i < 60 && !reads.some(t => t > switched + 200); i++) await page.waitForTimeout(250);
      must(reads.some(t => t > switched + 200), 'the conversation was not read while the pane showed the terminal');
      await page.waitForTimeout(TALK_SLOW + 1500);  // that read came back
      await pane.locator('.live-view [data-live-view="chat"]').click();
      const t0 = Date.now();
      await chat.getByText('The footer links are 18 px now.').waitFor({ timeout: 1000 })
        .catch(() => must(false, 'after Terminal the new message did not show at once in Chat (' + (Date.now() - t0) + ' ms)'));
      await shot('chat-after-terminal', pane);

      // select the helper's words to copy them; its newest message changes meanwhile: the selection stays
      const picked = await page.evaluate(() => {
        const box = document.querySelector('#live-dock [data-live-chat]');
        const p = [...box.querySelectorAll('.live-chat-msg[data-w="h"]')].find(x => /18 px/.test(x.textContent));
        const r = document.createRange(); r.selectNodeContents(p);
        const s = document.getSelection(); s.removeAllRanges(); s.addRange(r);
        return s.toString();
      });
      must(/18 px/.test(picked), 'the helper\'s words could not be selected');
      turns[turns.length - 1] = { ...turns[turns.length - 1], text: 'The footer links are 18 px now. Look at the menu page. Also checked the phone width.' };
      await page.waitForTimeout(4000 + TALK_SLOW + 1500);
      const still = await page.evaluate(() => document.getSelection().toString());
      must(still === picked, 'the selection was lost while the chat drew the newest message again');
      const copied = await page.evaluate(() => {
        let got = '';
        const take = e => { got = document.getSelection().toString(); e.preventDefault(); };
        document.addEventListener('copy', take, true);
        document.execCommand('copy');
        document.removeEventListener('copy', take, true);
        return got;
      });
      must(/18 px/.test(copied), 'a copy of the selected chat words gave nothing');
      await page.evaluate(() => document.getSelection().removeAllRanges());
      await chat.getByText(/Also checked the phone width/).waitFor({ timeout: 3000 })
        .catch(() => must(false, 'the chat did not catch up once the selection ended'));

      // the Chat page on the same slow line: Send empties the box and shows Sending at once, then the message lands
      await open('#chat');
      await page.locator('.chat-page').waitFor({ timeout: 20000 });
      const words = 'Please check the menu page on a phone';
      const field = page.locator('.chat-page textarea[data-thread]');
      await field.fill(words);
      // what the thread and the box show the moment Send is pressed (read in the page, the slow line has no say)
      await page.evaluate(() => {
        window.__seen = null;
        const t0 = performance.now(), box = document.querySelector('.chat-page textarea[data-thread]');
        const look = () => {
          const row = document.querySelector('.chat-page .msg-pending');
          if (row) window.__seen = {ms: performance.now() - t0, text: row.innerText, box: box.value};
          else requestAnimationFrame(look);
        };
        document.querySelector('.chat-page [data-key="send"]').addEventListener('click', () => requestAnimationFrame(look), {once: true, capture: true});
      });
      await act('chat.say', async () => {
        await page.locator('.chat-page [data-key="send"]').click();
        await page.waitForFunction(() => window.__seen, null, { timeout: 5000 });
      });
      const seen = await page.evaluate(() => window.__seen);
      must(seen.ms < 1000, 'Sending showed only after ' + Math.round(seen.ms) + ' ms on the slow line');
      must(seen.box === '', 'the message box still held the words while it sent');
      must(seen.text.includes('Sending') && seen.text.includes(words), 'the message on its way does not say Sending: ' + seen.text);
      await page.locator('.chat-page .msg-pending').waitFor({ state: 'detached', timeout: 30000 });
      must((await page.locator('.chat-page').innerText()).includes(words), 'the sent message is not in the thread');
    } finally {
      await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 }).catch(() => {});
    }
  },
};
