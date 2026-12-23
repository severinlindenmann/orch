// ORCH-3733 (UX audit 10 Dec, finding 2): a phone has ONE bottom bar. Before, the Live bar sat on top of the tab bar,
// with Review's answer bar above both, so a question's third answer lay under them. At 390 x 844 every answer of a
// three-answer question and every button of the answer bar is in sight and takes the tap, with nothing over it.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const MGR = { id: 't_mgr3733aa', key: '', title: 'Manager', kind: 'manager', name: null, pinned: true, parent: null, small: [],
  status: 'working', word: 'Working', detail: 'Looking at every helper', waiting_on: [], question: null, tool: 'Helper', model: 'Sonnet',
  mode: 'live', opened_at: null, open_seconds: 600, idle_seconds: null, closes_in_seconds: null, last_at: null, lines: [] };
const ASK = 'orch Companion 0.4.0 has the fix and updates itself. In Recordings, will you press Try Again on the 12:00 '
  + 'and 13:29 calls of 8 Dec and tell me how the transcript reads in Meetings?';
const ANSWERS = ['Transcript reads right', 'Still no transcript', 'Transcript is there but wrong'];

module.exports = {
  name: 'Phone: one bottom bar, every Review answer in sight',
  covers: ['page:review'],
  async run({ page, open, must, orch, shot, until }) {
    const tid = JSON.parse(orch('ticket', 'new', 'Meetings: a real recorded Teams call end to end', '--json')).id;
    // a busy Review as in the audit: every attention group has a card, so the filter row (Waiting, Quick look, Short
    // decision, Take your time, Answered) takes two lines on a phone and the card starts lower
    const other = JSON.parse(orch('ticket', 'new', 'Pick the hosting plan', '--json')).id;
    orch('ask', other, 'Should we pay 20 dollars a month for the bigger plan?', '--option', 'Yes, pay it', '--option', 'No, stay small');
    orch('ask', other, 'Which of the two logo sketches reads better?', '--option', 'The round one', '--option', 'The square one');
    orch('ask', tid, ASK, '--option', ANSWERS[0], '--option', ANSWERS[1], '--option', ANSWERS[2], '--recommend', ANSWERS[0]);
    const dress = st => {
      const into = st && (st.delta ? st.set : st);
      if (!st || st.unchanged || !into || typeof into !== 'object') return st;
      if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
      if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
      if (!st.delta || 'sessions' in into) into.sessions = [{ id: MGR.id, kind: 'manager', title: 'Manager', open: true }];
      return st;
    };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      route.fulfill({ response: res, json: dress(await res.json()) });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [MGR] } }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    await page.setViewportSize({ width: 390, height: 844 });
    await open('#home');
    await until(s => (s.review?.cards || []).some(c => c.id === 'core:q:' + tid + ':q1'), 'the question is on Review');
    await open('#review?card=' + encodeURIComponent('core:q:' + tid + ':q1'));
    await page.locator('.swipe-card:not(.under):not(.under2)', { hasText: ANSWERS[2] }).first().waitFor({ timeout: 15000 });
    await page.waitForFunction(() => document.body.dataset.liveTab === 'shut' && document.querySelector('#tabbar [data-tab="live"]'), null, { timeout: 10000 });
    const measure = () => page.evaluate(names => {
      const shown = e => !!e && e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && e.getBoundingClientRect().height > 0;
      // the bars on the bottom edge: the tabs and the live bar, each shown and wider than most of the window
      const bars = ['tabbar', 'live-bar'].map(id => document.getElementById(id)).filter(e => shown(e) && e.getBoundingClientRect().width > innerWidth * 0.8)
        .map(e => ({ id: e.id, top: Math.round(e.getBoundingClientRect().top), h: Math.round(e.getBoundingClientRect().height) }));
      const card = document.querySelector('.swipe-card:not(.under):not(.under2)');
      const hit = el => { if (!el) return { missing: true }; const b = el.getBoundingClientRect(), at = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
        return { top: Math.round(b.top), bottom: Math.round(b.bottom), ok: b.top >= 0 && b.bottom <= innerHeight && !!at && el.contains(at), on: at && !el.contains(at) ? (at.closest('[id]')?.id || String(at.className)) : '' }; };
      const opts = names.map(n => [n, hit([...card.querySelectorAll('button, [role=button]')].find(b => b.textContent.includes(n)))]);
      // the answer bar's own buttons (Later, Comment, None of these), not the rows of its closed Later menu
      const acts = [...document.querySelectorAll('.swipe-actions:not([hidden]) button, .swipe-later-row button')]
        .filter(b => shown(b) && !b.closest('[role=menu], [popover], .ui-menu-list, .swipe-later-menu')).map(b => [b.textContent.trim(), hit(b)]);
      return { bars, opts, acts };
    }, ANSWERS);
    // measured once the page stands still (the review list and the bars come in a moment apart)
    let r = await measure(), last = '';
    for (let i = 0; i < 20 && JSON.stringify(r) !== last; i++) { last = JSON.stringify(r); await page.waitForTimeout(250); r = await measure(); }
    console.log('[3733] ' + JSON.stringify(r) + ' filters=' + await page.evaluate(() => document.querySelector('nav.segmented')?.innerText.replace(/\s+/g, ' ') + ' h=' + document.querySelector('nav.segmented')?.offsetHeight));
    await shot('review-390');
    must(r.bars.length === 1 && r.bars[0].id === 'tabbar', 'the phone has ' + r.bars.length + ' bars at the bottom: ' + JSON.stringify(r.bars));
    for (const [n, h] of r.opts) must(h.ok, 'the answer "' + n + '" is not in sight or is covered: ' + JSON.stringify(h));
    must(r.acts.length >= 2, 'the answer bar shows ' + r.acts.length + ' buttons');
    for (const [n, h] of r.acts) must(h.ok, 'the answer bar button "' + n + '" is covered: ' + JSON.stringify(h));

    // the live page is one tab of the same bar: it shows the live bar above the tabs, its Helpers menu works, and a
    // second tap (or a page change) puts it away again
    const tab = page.locator('#tabbar [data-tab="live"]');
    must(await tab.count() === 1, 'the phone tabs have no tab for the live page');
    must(await tab.innerText() === 'Focus', 'the live tab is called "' + await tab.innerText() + '"');
    must(await tab.getAttribute('aria-expanded') === 'false', 'the live tab says it is open before a tap');
    await tab.click();
    await page.locator('#live-bar').waitFor({ state: 'visible', timeout: 5000 });
    must(await tab.getAttribute('aria-expanded') === 'true', 'the live tab does not say it is open');
    const two = await measure();
    must(two.bars.map(b => b.id).join() === 'tabbar,live-bar' && two.bars[1].top + two.bars[1].h <= two.bars[0].top + 1, 'the opened live bar does not stand above the tabs: ' + JSON.stringify(two.bars));
    await shot('live-open', null, [[390, 844]]);   // only this size: a wide window in between puts the live bar elsewhere
    const helpers = page.locator('#live-bar [data-key="lbar-helpers"]');
    const over = await helpers.evaluate(b => { const r = b.getBoundingClientRect(), at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return b.contains(at) ? '' : (at ? (at.closest('[id]')?.id || '') + ' ' + String(at.className) : 'nothing') + ' at ' + Math.round(r.top); });
    must(!over, 'something lies over Helpers in the opened live bar: ' + over);
    await helpers.click({ timeout: 10000 });
    await page.locator('#live-bar .lbar-pop').getByText('Manager').first().waitFor({ timeout: 5000 });
    await tab.click();
    await page.locator('#live-bar').waitFor({ state: 'hidden', timeout: 5000 });
    must(await tab.getAttribute('aria-expanded') === 'false', 'the live tab still says it is open');
    await tab.click();
    await page.locator('#live-bar').waitFor({ state: 'visible', timeout: 5000 });
    await page.locator('#tabbar [data-tab="home"]').click();
    await page.waitForFunction(() => location.hash === '#home');
    await page.locator('#live-bar').waitFor({ state: 'hidden', timeout: 5000 });
    // a wide window keeps the live bar as it was, and no live tab
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.locator('#live-bar').waitFor({ state: 'visible', timeout: 5000 });
    must(!(await tab.isVisible()), 'the live tab shows at 1280');
    await page.reload();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('#tabbar [data-tab="live"]').waitFor({ timeout: 10000 });
    must(!(await page.locator('#live-bar').isVisible()), 'after a reload the phone shows the live bar on the tabs again');
  },
};
