// The page name in the top bar stays a whole word (ORCH-3004, the 4 Dec look of develop): at 1440 with the Focus panel
// on the right the bar showed 'Ticket…' and 'Docu…', and at 390 (the menu open, the only time a phone shows the bar)
// Home showed 'H..', because Report a problem, Chat and New ticket kept their words. Now the bar's buttons drop their
// words to their icons first, and on a phone the buttons go to a second row when even that is not enough.
// Checked on Home, Tickets, a ticket and Documentation. The Focus answers are the test's own (as in
// a-review-beside-focus.cjs); no helper runs here.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const MANAGER = 't_mgr3004a';

module.exports = {
  name: 'Top bar: the page name stays a whole word beside Focus and on a phone',
  covers: ['page:docs'],
  async run({ page, open, settle, must, shot }) {
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
        if (!st.delta || 'sessions' in into) into.sessions = [...(into.sessions || []), { id: MANAGER, kind: 'manager', title: 'Manager', open: true }];
      }
      route.fulfill({ response: res, json: st });
    });
    const manager = { id: MANAGER, key: '', title: 'Manager', kind: 'manager', name: null, pinned: true, parent: null, small: [], status: 'idle',
      word: 'Idle', detail: '', waiting_on: [], question: null, tool: 'Helper', model: 'Sonnet', mode: 'live', opened_at: null, open_seconds: 600,
      idle_seconds: 180, closes_in_seconds: null, last_at: null, lines: [], open: true };
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [manager] } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    const was = page.viewportSize();
    await page.setViewportSize({ width: 1440, height: 900 });
    await open('#home');
    const st = await page.evaluate(() => fetch('/api/state', { cache: 'no-store' }).then(r => r.json()));
    const ticket = (st.tickets || []).find(t => t.status !== 'done' && t.status !== 'dropped') || (st.tickets || [])[0];
    must(ticket, 'the demo workspace has no ticket');
    const pages = [['#home', 'Home'], ['#tickets', 'Tickets'], ['#ticket/' + ticket.id, 'Tickets'], ['#docs', 'Documentation']];

    // the whole first word of the page name is inside the bar's room, and no button lies over it
    const look = () => page.evaluate(() => {
      const crumb = document.getElementById('crumb'), bar = crumb.closest('.topbar');
      const first = crumb.firstChild;
      const r = document.createRange();
      if (first && first.nodeType === 3) r.selectNodeContents(first); else if (first) r.selectNode(first); else r.selectNodeContents(crumb);
      const word = r.getBoundingClientRect(), box = crumb.getBoundingClientRect(), b = bar.getBoundingClientRect();
      const acts = [...bar.querySelectorAll('.topbar-actions > .btn, #topbar-build')].filter(n => n.offsetParent).map(n => n.getBoundingClientRect());
      const over = acts.some(a => a.left < word.right - 1 && a.right > word.left + 1 && a.top < word.bottom && a.bottom > word.top);
      return { text: crumb.textContent, word: Math.round(word.width), shown: Math.round(Math.min(word.right, box.right) - word.left),
        cut: word.right > box.right + 1 || word.bottom > box.bottom + 1, over, fit: bar.dataset.fit || '', barH: Math.round(b.height),
        sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        words: [...bar.querySelectorAll('.topbar-actions > .btn:not([hidden])')].map(n => n.getAttribute('aria-label') || n.textContent.trim()) };
    });
    const check = async (at, hash, name) => {
      await page.waitForFunction(n => (document.getElementById('crumb')?.textContent || '').startsWith(n), name, { timeout: 15000 });
      await page.waitForTimeout(400);
      const r = await look();
      must(!r.cut && !r.over && r.shown >= r.word - 1, `${at} ${hash}: the page name '${name}' is cut in the top bar ${JSON.stringify(r)}`);
      must(r.sideways <= 1, `${at} ${hash}: the page scrolls sideways ${JSON.stringify(r)}`);
      must(r.words.every(Boolean), `${at} ${hash}: a top bar button has no name ${JSON.stringify(r)}`);
      return r;
    };

    // 1440 with the Focus panel on the right
    await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
    await page.evaluate(id => window.LiveLayer.open(id), MANAGER);
    await page.locator('#live-dock .live-pane').first().waitFor({ timeout: 15000 });
    await page.evaluate(() => window.LiveLayer.place('right'));
    await page.locator('#live-dock[data-mode="right"]').waitFor({ timeout: 10000 });
    // moved inside the page (a reload would start without the panel)
    const go = async hash => { await page.evaluate(h => { location.hash = h; }, hash); await settle(); };
    for (const [hash, name] of pages) {
      await go(hash);
      const r = await check('1440 beside Focus', hash, name);
      if (hash.startsWith('#ticket/')) await shot('ticket-1440-focus');
      if (hash === '#docs') await shot('docs-1440-focus');
      must(r.barH <= 64, `1440 beside Focus ${hash}: the top bar takes two rows ${JSON.stringify(r)}`);
    }
    // every width around the points where the words stop fitting: a name cut by one pixel is cut too (whole-pixel
    // measuring missed it: on the Linux check 'Home' lost a pixel at 1440 and the bar kept its words)
    await go('#docs');
    for (let w = 1150; w <= 1560; w += 1) {
      await page.setViewportSize({ width: w, height: 900 });
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
      const r = await look();
      must(!r.cut && r.shown >= r.word - 1, `${w} beside Focus #docs: the page name 'Documentation' is cut in the top bar ${JSON.stringify(r)}`);
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    // a wide window keeps the buttons' words
    await page.evaluate(() => window.LiveLayer.place('bar'));
    await page.setViewportSize({ width: 1920, height: 1080 });
    await go('#tickets');
    const wide = await check('1920', '#tickets', 'Tickets');
    must(!wide.fit, `1920: the top bar buttons lost their words with room to spare ${JSON.stringify(wide)}`);

    // 390: the bar shows with the menu open
    await page.setViewportSize({ width: 390, height: 844 });
    for (const [hash, name] of pages) {
      await go(hash);
      const toggle = page.locator('[data-testid="tabbar-more"]');
      if (!(await page.locator('.sidebar[data-open=true]').count())) await toggle.click();
      await page.locator('.sidebar[data-open=true]').waitFor({ timeout: 10000 });
      await check('390', hash, name);
      if (hash === '#home') await shot('home-390-menu');
      if (await page.locator('.sidebar[data-open=true]').count()) await toggle.click();
    }
    await page.setViewportSize(was);
  },
};
