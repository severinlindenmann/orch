// Every chat and terminal opens at its newest line and stays there (ORCH-6874): the live pane's Chat and Terminal, the
// ticket page's Conversation, the Chats page's ticket chat and a role's chat, each with a long history that comes late,
// at 1280 wide (at a phone's width: f-stay-at-end-phone.cjs), after another tab, a resize, a redraw of the pane and a reload. Only a person who scrolled up
// keeps their place, and gets a button back to the end.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const PIC = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="240"><rect width="300" height="240" fill="gray"/></svg>');

// how far the box is from its end, after the page came to rest
const GAP = sel => {
  const b = [...document.querySelectorAll(sel)].find(x => x.getClientRects().length);
  return b ? { gap: Math.round(b.scrollHeight - b.clientHeight - b.scrollTop), room: Math.round(b.scrollHeight - b.clientHeight), top: Math.round(b.scrollTop) } : null;
};

module.exports = {
  name: 'Chats and terminals open at the newest line and stay there, unless the person scrolled up',
  covers: ['page:ticket', 'page:chat'],
  async run({ page, ids, open, reload, must, orch, orchAsPerson, python, act, shot, addonOn, addonOff }, sizes = [[1280, 800]], only = '') {
    const fails = [];
    const fail = m => { fails.push(m); console.log('   - ' + m); };
    const sp = JSON.parse(orch('space', 'new', 'Photo archive', '--goal', 'Every photo found in a minute', '--json')).space;
    const tid = idOf(orch('ticket', 'new', 'Sort the photo archive', '--space', sp.id));
    must(tid, 'no ticket was made');
    for (let i = 1; i <= 14; i++) orch('chat', 'reply', '--ticket', tid, `Folder ${i} is sorted, doubles moved aside, the rest keeps its names.`);
    python(`
import sys
from pathlib import Path
from orch import adapters, runs, tickets
tickets.record_session(Path.cwd(), sys.argv[1], adapters.chosen(Path.cwd()), "ct-end-0001", runs.host())
`, tid);

    const turns = [];
    const say = n => { for (let i = 0; i < n; i++) { const k = turns.length; turns.push({ w: k % 3 ? 'h' : 'y', at: new Date(Date.now() - (500 - k) * 1000).toISOString(), text: `Line ${k}: the photos of month ${k % 12 + 1} are sorted and named, the doubles moved aside.` }); } };
    say(60);
    let slow = 1200;
    await page.route(/\/api\/talk\/t_[a-z0-9]+$/, async route => {  // every chat: the ticket's and a space lead's
      await new Promise(r => setTimeout(r, slow));
      route.fulfill({ contentType: 'application/json', body: JSON.stringify({ available: true, turns, more: false }) }).catch(() => {});
    });
    // a screen of 300 lines, as the terminal bridge sends it
    const screen = Array.from({ length: 300 }, (_, i) => `$ step ${i + 1} of the photo sort`).join('\r\n');
    await page.route(/\/api\/term\/stream\?/, route => route.fulfill({ contentType: 'text/event-stream', body:
      'retry: 600000\n\nevent: hello\ndata: {"typing_allowed":false,"page":"p1"}\n\nevent: screen\ndata: ' +
      JSON.stringify({ cols: 100, rows: 30, data: Buffer.from(screen).toString('base64') }) + '\n\n' }));
    await page.route(/\/api\/term\/(size|typing)$/, route => route.fulfill({ contentType: 'application/json', body: '{}' }));
    // its last line moves with every message, as a helper's does: a chat where nothing moves is read once a minute only
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ contentType: 'application/json', body: JSON.stringify(
      { sessions: [{ id: tid, kind: '', status: 'working', word: 'Working', lines: [`line ${turns.length}`], started: true }] }) }));
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into && (!st.delta || 'addons' in into)) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      route.fulfill({ response: res, json: st }).catch(() => {});
    });
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    // at the end: within 4 px, after the page had a moment; the box must have something to scroll
    const atEnd = async (sel, what, least = sel === TERM ? 0 : 40) => {
      let g = null;
      for (let i = 0; i < 20; i++) {
        g = await page.evaluate(GAP, sel);
        if (g && g.room >= least && g.gap <= 4) break;
        await page.waitForTimeout(250);
      }
      await page.waitForTimeout(600);  // and it stays
      g = await page.evaluate(GAP, sel);
      if (!g || g.room < least || g.gap > 4) fail(`${what}: ${JSON.stringify(g)}`);
    };
    const CHAT = '#live-dock [data-live-chat]', TERM = '#live-dock .term-screen', VIEW = '#live-dock .xterm-viewport';
    const view = async v => {
      // the switch itself where the pane shows it; a narrow or phone pane keeps it in a menu, so what it does is called
      await page.evaluate(([id, v]) => {
        const b = document.querySelector(`#live-dock button[data-live-view="${v}"][data-session]:not(.live-opt)`);
        if (b) b.click(); else { liveViewSet(id, v); liveLayerFill(); }
      }, [tid, v]);
      await page.waitForTimeout(200);
    };
    const openPane = async () => {
      await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 20000 });
      await page.evaluate(id => window.LiveLayer.open(id), tid);
      await page.locator(CHAT).first().waitFor({ state: 'attached', timeout: 20000 });
    };
    const scrollUp = async sel => {
      const box = page.locator(sel).filter({ visible: true }).first();
      await box.hover();
      await page.mouse.wheel(0, -600);
      await page.waitForTimeout(400);
    };

    // the reader's place (f-keep-place.cjs): the first message they see whole, and how far it is from the top of the chat
    const reading = () => page.evaluate(s => {
      const b = document.querySelector(s), y = b.getBoundingClientRect().top;
      for (const p of b.querySelectorAll('.live-chat-msg p')) {
        const m = /^(Line|Folder) \d+/.exec(p.textContent), r = p.getBoundingClientRect();
        if (m && r.top >= y) return { line: m[0], y: Math.round(r.top - y), top: Math.round(b.scrollTop) };
      }
      return null;
    }, CHAT);
    const stays = async (was, what) => {
      const now = await page.evaluate(([s, line]) => {
        const b = document.querySelector(s), p = [...b.querySelectorAll('.live-chat-msg p')].find(x => new RegExp('^' + line + '\\b').test(x.textContent));
        return p ? { line, y: Math.round(p.getBoundingClientRect().top - b.getBoundingClientRect().top), top: Math.round(b.scrollTop) } : null;
      }, [CHAT, was?.line || 'none']);
      if (!was || !now || Math.abs(now.y - was.y) > 4) fail(`${what}: the place did not stay ${JSON.stringify([was, now])}`);
    };
    const keepPlace = async () => {
      slow = 0;
      await open('#home');
      await openPane();
      await page.getByText(`Line ${turns.length - 1}:`).first().waitFor({ state: 'attached', timeout: 20000 });
      await page.keyboard.press('Shift');
      await page.waitForTimeout(600);
      await scrollUp(CHAT);
      const before = await reading();
      say(1);
      await page.getByText(`Line ${turns.length - 1}:`).first().waitFor({ state: 'attached', timeout: 20000 });
      await page.waitForTimeout(500);
      await stays(before, 'a new message came');
      // the very top counts as a place too, by wheel or by anything else that scrolls there (find in page)
      const atTop = async what => {
        await page.waitForTimeout(500);
        const g = await page.evaluate(GAP, CHAT);
        if (!g || g.top > 4) fail(`live chat, scrolled to its very top ${what}: pulled away` + ` ${JSON.stringify(g)}`);
      };
      await page.locator(CHAT).filter({ visible: true }).first().hover();
      await page.mouse.wheel(0, -20000);
      await atTop('from further up');
      say(1);
      await page.getByText(`Line ${turns.length - 1}:`).first().waitFor({ state: 'attached', timeout: 20000 });
      await atTop('and a new message came');
      await page.evaluate(s => document.querySelector(s)._stay.latest(), CHAT);
      await atEnd(CHAT, 'live chat, back at the end from its top');
      await page.evaluate(s => { document.querySelector(s).scrollTop = 0; }, CHAT);
      await atTop('from the end');
      // the whole panel drawn again (a status change) under somebody reading further up: the same line stays there
      await page.evaluate(s => document.querySelector(s)._stay.latest(), CHAT);
      await scrollUp(CHAT);
      const was = await reading();
      await page.evaluate(s => { document.querySelector(s).ctOld = true; liveLayerPainted = ''; liveLayerPaint(); }, CHAT);
      await page.waitForTimeout(1000);
      must(await page.evaluate(s => !document.querySelector(s).ctOld, CHAT), 'the panel was not drawn again');
      await stays(was, 'the panel drawn again');

      // scrolled up right after opening, while the long history is still on its way: what they read stays where it is
      for (const turn of [-300, -20000]) {
        slow = 4000;
        await reload();
        await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 20000 });
        await page.keyboard.press('Shift');
        await page.waitForTimeout(600);
        await openPane();
        await page.waitForFunction(s => { const b = document.querySelector(s); return b && b.scrollHeight - b.clientHeight > 300; }, CHAT, { timeout: 3000 }).catch(() => {});
        await page.locator(CHAT).filter({ visible: true }).first().hover();
        await page.mouse.wheel(0, turn);
        await page.waitForTimeout(400);
        must(!await page.getByText('Line 0:').count(), 'the history was there before the person scrolled');
        const was = await reading();
        await page.getByText(`Line ${turns.length - 1}:`).first().waitFor({ state: 'attached', timeout: 20000 });
        await page.waitForTimeout(700);
        await stays(was, `turned ${turn} while the history loads`);
        await page.evaluate(id => window.LiveLayer.close?.(id), tid);
      }
    };

    if (only === 'place') {
      for (const [width, height] of sizes) { await page.setViewportSize({ width, height }); await keepPlace(); }
      must(!fails.length, 'the reader lost their place:\n  ' + fails.join('\n  '));
      return;
    }

    // the seeded lunch ticket has a question waiting, so it is Review's card: a long chat on it for the panel
    for (let i = 1; i <= 14; i++) orch('chat', 'reply', '--ticket', ids.lunch, `Place ${i} is open on Friday and takes a table of eight.`);
    orchAsPerson('config', 'set', 'workflow.decision_first', 'on');
    // a ticket that runs by itself: its page has a Chat of runs and messages
    const role = idOf(orchAsPerson('ticket', 'new', 'Count the new photos'));
    for (let i = 1; i <= 14; i++) orch('chat', 'reply', '--ticket', role, `Count ${i}: all new photos have a date and a place.`);
    await open('#home');
    addonOn('automation');
    orchAsPerson('automation', 'script', 'add', 'count-photos', '--', 'echo', 'photos counted');
    orchAsPerson('automation', 'repeat', role, 'monthly 1 03:00', '--script', 'count-photos');

    // the helper's own chat on the Chat page (no ticket): one question, many answers
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page textarea[data-thread]').fill('Which folders are left?');
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    for (let i = 1; i <= 14; i++) orch('chat', 'reply', `Folder ${i} is still to sort, about two hundred photos in it.`);

    for (const [w, h] of sizes) {
      const at = s => `${s} (${w} wide)`;
      await page.setViewportSize({ width: w, height: h });
      slow = 1200;
      await open('#home');
      await openPane();
      await page.getByText(`Line ${turns.length - 1}:`).first().waitFor({ state: 'attached', timeout: 20000 });
      await atEnd(CHAT, at('live chat, long history that came late'));
      // a picture that loads late inside the last messages
      await page.evaluate(([s, src]) => { const b = document.querySelector(s), img = document.createElement('img'); img.alt = 'late'; b.lastElementChild.append(img); setTimeout(() => { img.src = src; }, 300); }, [CHAT, PIC]);
      await page.waitForTimeout(900);
      await atEnd(CHAT, at('live chat, a picture loaded late'));
      await view('term');
      await page.locator('#live-dock .xterm-screen').first().waitFor({ state: 'attached', timeout: 20000 });
      await atEnd(TERM, at('terminal, opened'));
      await atEnd(VIEW, at('terminal history, opened'));
      say(3);  // said while the terminal shows
      await page.waitForTimeout(6000);
      await view('chat');
      await atEnd(CHAT, at('live chat, back from the terminal'));
      await view('term');
      await atEnd(TERM, at('terminal, back from the chat'));
      await atEnd(VIEW, at('terminal history, back from the chat'));
      await page.setViewportSize({ width: w - 40, height: h - 250 });
      await atEnd(TERM, at('terminal, after a resize'));
      await atEnd(VIEW, at('terminal history, after a resize'));
      // the person turns back in the helper's history: the place stays, the button brings the newest line back
      await view('term');
      await atEnd(VIEW, at('terminal history, before turning back'));
      await page.keyboard.press('Shift');  // (after a reload the first key starts the page's motion again)
      await page.waitForTimeout(600);
      await scrollUp('#live-dock .xterm-screen');
      const back = await page.evaluate(GAP, VIEW);
      if (!back || back.gap <= 4) fail(at('terminal history, turned back: it jumped to the end') + ` ${JSON.stringify(back)}`);
      const latest = page.locator('#live-dock [data-jump-end]').filter({ visible: true });
      if (!await latest.count()) fail(at('terminal history, turned back: no button to the end'));
      else {
        await latest.first().click();
        await atEnd(VIEW, at('terminal history, after the button to the end'));
      }
      await view('chat');
      await atEnd(CHAT, at('live chat, after a resize'));
      // the pane taken out of the page and put back, as a redraw of the layer does
      await page.evaluate(() => { const p = document.querySelector('#live-dock .live-pane'), to = p.parentNode, next = p.nextSibling; p.remove(); to.insertBefore(p, next); });
      await atEnd(CHAT, at('live chat, after the pane was drawn again'));
      await page.setViewportSize({ width: w, height: h });
      await reload();
      await openPane();
      await page.getByText(`Line ${turns.length - 1}:`).first().waitFor({ state: 'attached', timeout: 20000 });
      await atEnd(CHAT, at('live chat, after a reload'));

      // the person scrolls up: the place stays, a new message does not pull them down, the button does
      // (after a reload the first key or press starts the page's motion again, which slides the panel once: not this test)
      await page.keyboard.press('Shift');
      await page.waitForTimeout(600);
      await scrollUp(CHAT);
      const was = await reading();
      say(1);
      await page.getByText(`Line ${turns.length - 1}:`).first().waitFor({ state: 'attached', timeout: 20000 });
      await page.waitForTimeout(500);
      await stays(was, at('live chat, scrolled up'));
      // a slow turn, a few pixels at a time while the page changes, gets away from the end too
      await page.evaluate(s => { const b = document.querySelector(s); b._stay.latest(); window.ctBusy = setInterval(() => b.classList.toggle('ct-busy'), 30); }, CHAT);
      await page.locator(CHAT).filter({ visible: true }).first().hover();
      for (let i = 0; i < 12; i++) { await page.mouse.wheel(0, -4); await page.waitForTimeout(70); }
      await page.waitForTimeout(900);
      const slowly = await page.evaluate(GAP, CHAT);
      await page.evaluate(() => clearInterval(window.ctBusy));
      if (!slowly || slowly.gap < 30) fail(at('live chat, a slow turn up was pulled back') + ` ${JSON.stringify(slowly)}`);
      await scrollUp(CHAT);
      const jump = page.locator('#live-dock [data-jump-end]').filter({ visible: true });
      if (!await jump.count()) fail(at('live chat, scrolled up: no button to the end'));
      else {
        await shot(`scrolled-up-${w}`, null, [[w, h]]);
        await jump.first().click();
        await atEnd(CHAT, at('live chat, after the button to the end'));
        if (await jump.count()) fail(at('the button to the end stayed at the end'));
        // by keyboard: the cursor goes to the chat, not to the top of the page
        await scrollUp(CHAT);
        await jump.first().focus();
        await page.keyboard.press('Enter');
        await atEnd(CHAT, at('live chat, after the button by keyboard'));
        if (!await page.evaluate(s => document.activeElement === document.querySelector(s), CHAT)) fail(at('the button by keyboard lost the cursor'));
        if (w > 720) {  // on a big window too
          await page.setViewportSize({ width: 1920, height: 1080 });
          await atEnd(CHAT, 'live chat, after the window grew to 1920');
          await scrollUp(CHAT);
          await shot('scrolled-up-1920', null, [[1920, 1080]]);
          await page.setViewportSize({ width: w, height: h });
        }
      }
      await page.evaluate(id => window.LiveLayer.close?.(id), tid);

      // the ticket page's Conversation
      const CONV = '.history-scroll';
      await open(`#ticket/${tid}?tab=conversation`);
      await atEnd(CONV, at('conversation, opened'));
      await page.locator('[role="tab"][data-tab="overview"]').click();
      await page.locator('[role="tab"][data-tab="conversation"]').click();
      await atEnd(CONV, at('conversation, back from another tab'));
      await page.setViewportSize({ width: w - 40, height: h - 200 });
      await atEnd(CONV, at('conversation, after a resize'));
      await page.setViewportSize({ width: w, height: h });
      await reload();
      await atEnd(CONV, at('conversation, after a reload'));

      // a space's Chat tab
      await open(`#space/${sp.id}/chat`);
      // the lead helper started (a stand-in): its chat is the pane's (the same box every ticket chat uses)
      const start = page.getByRole('button', { name: 'Start the lead helper' }).first();
      await page.locator('.space-chat-area .pane').first().waitFor({ timeout: 20000 });
      if (await start.count()) await start.click();
      await page.locator('.space-chat-area [data-live-chat]').first().waitFor({ timeout: 30000 }).catch(() => {});
      await atEnd('.space-chat-area [data-live-chat]', at('space chat, opened'));

      // the Review panel's Chat (a phone's too: the log scrolls in itself)
      await open(`#review?card=core:q:${ids.lunch}:q1&ticket=${ids.lunch}&tab=chat`);
      await atEnd('.review-ticket [data-live-chat]', at('review panel chat, opened'));

      // a role's Chat
      await open(`#ticket/${role}`);
      await page.locator('[role="tab"][data-tab="chat"]').click({ timeout: 30000 });
      await atEnd('[data-role-thread]', at('role chat, opened'));

      // the Chats page
      const LOG = '.chat-page [data-live-chat]';
      await open(`#chat/${tid}`);
      await atEnd(LOG, at('Chats page, opened'));
      await page.setViewportSize({ width: w - 40, height: h - 250 });
      await atEnd(LOG, at('Chats page, after a resize'));
      await page.setViewportSize({ width: w, height: h });
      await reload();
      await atEnd(LOG, at('Chats page, after a reload'));
      await open('#tickets');
      await open(`#chat/${tid}`);
      await atEnd(LOG, at('Chats page, back from another page'));

      // the helper's own chat there
      const OWN = '.chat-page .chat-log';
      const own = await page.evaluate(() => (state.chat?.chats || []).find(c => c.title === 'Which folders are left?')?.id);
      must(own, 'the helper chat is not in the list');
      await open(`#chat/${own}`);
      await atEnd(OWN, at('own chat, opened'));
      // read further up there, then another chat and back: each opens at its newest line, and no button is left over
      await page.keyboard.press('Shift');
      await scrollUp(OWN);
      if (!await page.locator('.chat-page [data-jump-end]').count()) fail(at('own chat, scrolled up: no button to the end'));
      await open(`#chat/${tid}`);
      await atEnd(LOG, at('Chats page, after another chat was read further up'));
      if (await page.locator('.chat-page [data-jump-end]').count()) fail(at('the button of another chat stayed on the page'));
      await open(`#chat/${own}`);
      await atEnd(OWN, at('own chat, opened again'));
      await page.setViewportSize({ width: w - 40, height: h - 250 });
      await atEnd(OWN, at('own chat, after a resize'));
      await page.setViewportSize({ width: w, height: h });
      await reload();
      await atEnd(OWN, at('own chat, after a reload'));
    }
    await addonOff('automation');
    must(!fails.length, 'not at the newest line:\n  ' + fails.join('\n  '));
  },
};
