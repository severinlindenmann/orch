// O-07 improved (owner, 28 Nov after clicking the preview: "the ticket history like a chat is not there anymore, why").
// The first build of O-07 took ORCH-777's chat-like history off the Overview and left only the plain list on Activity.
// It is back as the ticket's Conversation, built two ways for the owner to pick one (?conversation=a|b):
//   A (default) a "Conversation" tab right beside Overview; the Overview ends with the last three and "Open the conversation";
//   B the Overview's lower half, under the compact state.
// Checked on a real ticket: what was asked opens it on the person's side, the helper's question with the answer, what
// the helper and the person said, newest at the bottom; it scrolls inside its own area and opens at the newest line; a
// new message arrives at the bottom while the person is there; in every layout (1440, 1920, the Live bar, the Focus panel
// at 40 % with the side menu open and closed, 390) it fits the page area and the page does not scroll sideways.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const SESSION = 't_conv0001';

const LOOK = () => {
  const box = document.querySelector('.history-scroll'), main = document.querySelector('main');
  if (!box || !box.getClientRects().length) return { shown: false };
  const r = box.getBoundingClientRect(), area = main.getBoundingClientRect();
  const items = [...box.querySelectorAll('.history-msg, .history-event')];
  const last = items[items.length - 1], first = items[0];
  const pad = parseFloat(getComputedStyle(document.body).getPropertyValue('--live-pad')) || 0;
  const foot = document.querySelector('[data-key="conversation-foot"]'), fr = foot && foot.getBoundingClientRect();
  return { shown: true, n: items.length, scrolls: box.scrollHeight > box.clientHeight + 1, atBottom: box.scrollHeight - box.scrollTop - box.clientHeight < 4,
    lastText: last ? last.innerText.replace(/\s+/g, ' ') : '', firstMine: !!first && first.classList.contains('mine'),
    firstRight: first ? Math.round(r.right - first.getBoundingClientRect().right) : null, boxH: Math.round(r.height), h: innerHeight, top: Math.round(r.top),
    bottom: Math.round(r.bottom), footBottom: fr ? Math.round(fr.bottom) : Math.round(r.bottom), scrolled: Math.round(window.scrollY), floor: innerHeight - pad, inArea: r.left >= area.left - 1 && r.right <= area.right + 1,
    sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth };
};

module.exports = {
  name: 'Ticket page: the conversation is back, as its own tab (A) or the Overview\'s lower half (B), newest at the bottom',
  covers: ['page:ticket'],
  async run({ page, open, settle, must, orch, orchAsPerson }) {
    const tid = idOf(orchAsPerson('ticket', 'new', 'Make the spring deck'));
    orchAsPerson('ticket', 'edit', tid, '--note', 'Make the deck for Friday: 8 slides, the new logo, the spring numbers.');
    orch('chat', 'reply', '--ticket', tid, 'I am on it. A first draft comes by noon.');
    orch('ask', tid, 'Which colour for the title slide?', '--option', 'Blue', '--option', 'Green');
    orchAsPerson('answer', tid, 'q1', 'Blue');
    orchAsPerson('chat', 'say', '--ticket', tid, 'Use the new logo please.');
    for (let i = 1; i <= 10; i++) orch('chat', 'reply', '--ticket', tid, `Slide ${i} is done.`);
    const sess = { id: SESSION, key: '', title: 'Plain terminal', kind: 'terminal', name: null, pinned: true, parent: null, small: [], status: 'idle', word: 'Open',
      detail: '', waiting_on: [], question: null, tool: '', model: '', mode: 'live', opened_at: null, open_seconds: 600, idle_seconds: 180, closes_in_seconds: null,
      last_at: null, lines: [], open: true };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json(), into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
        if (!st.delta || 'sessions' in into) into.sessions = [...(into.sessions || []), { id: SESSION, kind: 'terminal', title: 'Plain terminal', open: true }];
      }
      route.fulfill({ response: res, json: st });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [sess] } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    const problems = [];
    const want = (ok, why) => { if (!ok) problems.push(why); };
    const way = async w => { await page.evaluate(x => localStorage.setItem('orch.ticket.conversation', x), w); };
    const layout = async (w, h, mode, side) => {
      await page.setViewportSize({ width: w, height: h });
      await open('#home');
      await page.evaluate(([id, width, m, s]) => {
        /* eslint-disable no-undef */
        const key = liveLayerKey(String(state.workspace || ''));
        if (m === 'none') localStorage.removeItem(key);
        else localStorage.setItem(key, JSON.stringify({ mode: m, last: m, back: m, width, panes: [id], cur: id }));
        localStorage.setItem('orch.nav.side', s);
        /* eslint-enable no-undef */
      }, [SESSION, Math.round(w * 0.4), mode, side]);
      await page.reload(); await settle();
    };
    const shots = process.env.CONVERSATION_SHOTS;
    let newest = /Slide 10 is done\./;
    const look = async (hash, where, half) => {
      await open(hash); await settle(); await page.waitForTimeout(400);
      const m = await page.evaluate(LOOK);
      const at = where + ': ';
      if (!m.shown) { problems.push(at + 'no conversation on the page'); return m; }
      want(m.n >= 13, at + `only ${m.n} entries`);
      want(m.scrolls, at + 'the conversation does not scroll inside its own area (the page grows instead)');
      want(m.atBottom, at + 'it does not open at the newest line');
      want(newest.test(m.lastText), at + `the newest entry is not at the bottom: "${m.lastText.slice(0, 60)}"`);
      want(m.inArea, at + 'the conversation reaches past the page area');
      want(m.sideways <= 1, at + `the window scrolls sideways by ${m.sideways} px`);
      if (half) want(m.top > 300, at + `the conversation is not under the compact Overview (top ${m.top})`);
      // the page ends at the window's foot, above the Live bar (unless the area is at its smallest, 280 px, and the page scrolls)
      if (m.boxH > 285) want(m.scrolled === 0 && m.footBottom <= m.floor + 2, at + `the page does not end above the window foot (foot ${m.footBottom} > ${m.floor}, scrolled ${m.scrolled})`);
      if (shots) await page.screenshot({ path: `${shots}/${where.replace(/[^a-z0-9]+/gi, '-')}.png` });
      return m;
    };

    // ---- A (default): the Overview ends with the last three and "Open the conversation"; the tab is beside Overview
    await layout(1440, 900, 'none', 'wide');
    await way('a');
    await open('#ticket/' + tid); await settle();
    const tabs = await page.locator('[role="tab"]').evaluateAll(ns => ns.map(n => n.dataset.tab));
    must(tabs[0] === 'overview' && tabs[1] === 'conversation', 'A: the Conversation tab is not right beside Overview: ' + tabs.join(', '));
    const latest = page.locator(`[data-key="overview-latest-${tid}"]`);
    must(await latest.locator('.history-event').count() === 3, 'A: the Overview does not end with the last three');
    must(/Slide 10 is done\./.test((await latest.locator('.history-event').last().innerText())), 'A: the newest of the three is not at the bottom');
    await page.locator('[data-key="overview-open-conversation"]').click();
    await page.waitForFunction(() => /tab=conversation/.test(location.hash));
    const a = await look('#ticket/' + tid + '?tab=conversation', '1440 A');
    must(a.firstMine && a.firstRight <= 24, 'A: what was asked does not open the conversation on the person\'s side');
    const said = page.locator('#ticket-panel-conversation .history-msg', { hasText: 'Which colour for the title slide?' });
    must(/Blue/.test(await said.innerText()), 'A: the helper\'s question does not show its answer');
    must(await page.locator('#ticket-panel-conversation .history-msg.mine', { hasText: 'Use the new logo please.' }).count() === 1, 'A: what the person said is not on the person\'s side');
    // a new message arrives at the bottom while the person is there
    orch('chat', 'reply', '--ticket', tid, 'All slides are done, have a look.');
    await page.waitForFunction(() => /All slides are done/.test(document.querySelector('.history-scroll')?.innerText || ''), null, { timeout: 15000 });
    await page.waitForTimeout(300);
    const after = await page.evaluate(LOOK);
    must(after.atBottom && /All slides are done/.test(after.lastText), 'A: a new message does not show at the bottom: ' + JSON.stringify(after));
    newest = /All slides are done/;
    for (const [w, h] of [[1440, 900], [1920, 1080]]) {
      await layout(w, h, 'none', 'wide'); await look('#ticket/' + tid + '?tab=conversation', `${w} A`);
      await layout(w, h, 'bar', 'wide'); await look('#ticket/' + tid + '?tab=conversation', `${w} A Live bar`);
      for (const side of ['wide', 'rail']) { await layout(w, h, 'right', side); await look('#ticket/' + tid + '?tab=conversation', `${w} A Focus 40% menu ${side === 'wide' ? 'open' : 'closed'}`); }
    }
    await layout(390, 844, 'none', 'wide'); await look('#ticket/' + tid + '?tab=conversation', '390 A');

    // ---- B: the conversation is the Overview's lower half; there is no tab, and ?tab=conversation shows the Overview
    await layout(1440, 900, 'none', 'wide');
    await way('b');
    await page.reload(); await settle();
    for (const [w, h] of [[1440, 900], [1920, 1080]]) {
      await layout(w, h, 'none', 'wide'); await look('#ticket/' + tid, `${w} B`, true);
      await layout(w, h, 'bar', 'wide'); await look('#ticket/' + tid, `${w} B Live bar`, true);
      for (const side of ['wide', 'rail']) { await layout(w, h, 'right', side); await look('#ticket/' + tid, `${w} B Focus 40% menu ${side === 'wide' ? 'open' : 'closed'}`, true); }
    }
    await layout(390, 844, 'none', 'wide'); await look('#ticket/' + tid, '390 B', true);
    must(!(await page.locator('#ticket-tab-conversation').count()), 'B: there is still a Conversation tab');
    must(!(await page.locator(`[data-key="overview-latest-${tid}"]`).count()), 'B: the Overview shows the last three as well');
    // ?conversation=a in the address picks way A again for this browser
    const url = new URL(page.url()); url.search = '?conversation=a';
    await page.goto(url.toString()); await settle();
    must(await page.evaluate(() => localStorage.getItem('orch.ticket.conversation')) === 'a', '?conversation=a did not choose way A');
    await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0 || k === 'orch.nav.side' || k === 'orch.ticket.conversation').forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
    must(!problems.length, `${problems.length} problems with the conversation:\n  ${problems.join('\n  ')}`);
  },
};
