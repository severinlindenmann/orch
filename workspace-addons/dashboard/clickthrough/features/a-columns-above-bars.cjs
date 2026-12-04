// The columns that scroll in themselves end above the bars at the bottom (ORCH-2709, ORCH-2686), in the real page:
// the ticket's Properties column with a long Done when, and Review's list beside the card with every card shown.
// Both are measured where the page opens (scroll 0), which is where they ran under the Live bar or panel: their
// height was worked out as if they already stuck under the top bar. Then the page and the column are scrolled to
// their ends and the column's last line must be readable: above the bar, and nothing lying over it.
// Sizes: 1280, 1440 and 1920 with the Live bar and with the panel open at the bottom, and a phone (390) with the
// Live bar and the tab bar, where Properties is a sheet.
// The page's state is told the live-session add-on and its Preview switch are on; no helper can run here, so the
// sessions answer is the test's own (as in a-review-beside-focus.cjs).
const fs = require('node:fs');
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const IDS = { work: 't_col2709a', manager: 't_mgr2709a' };
const LONG = Array.from({ length: 22 }, (_, i) => `Part ${i + 1}: the room for month ${i + 1} is booked, the menu is chosen and every guest has a seat.`).join(' ');
const SIZES = [[1280, 800], [1440, 900], [1920, 1080]];

module.exports = {
  name: 'Columns end above the bars: a long Done when and Review\'s whole list can be read to their end',
  covers: ['page:ticket', 'page:review'],
  async run({ page, open, orch, orchAsPerson, python, until, must }) {
    const made = [];
    try { await walk(); } finally { tidy(); }
    // the tickets made here are closed again, so later click-throughs find the lists they expect
    function tidy() { for (const tid of made) { try { orchAsPerson('ticket', 'status', tid, 'dropped'); } catch (e) { /* already closed */ } } }
    async function walk() {
    const create = title => python('import sys; from pathlib import Path; from orch import tickets; print(tickets.create(Path.cwd(), sys.argv[1], "agent:standin")["id"])', title).trim();
    const long = create('Plan the year of team lunches');
    made.push(long);
    orch('ticket', 'edit', long, '--owner', 'Anna', '--due', '2026-12-20', '--done-when', LONG);
    for (let i = 1; i <= 7; i++) {
      const tid = create('Column ' + i + ': poster for month ' + i);
      orch('check', 'add', tid, 'Draw the poster');
      orch('check', 'done', tid, 'c1', '--note', 'Poster ' + i + ' drawn.');
      orch('ticket', 'summary', tid, 'Month ' + i + ' has a poster with the three new dishes.');
      orch('ticket', 'status', tid, 'done');
      made.push(tid);
    }
    const sess = (id, key, title, status, word, extra = {}) => ({ id, key, title, kind: null, name: null, pinned: false, parent: null, small: [],
      status, word, detail: '', waiting_on: [], question: null, tool: 'Helper', model: 'Sonnet', mode: 'live', opened_at: null,
      open_seconds: 600, idle_seconds: status === 'idle' ? 180 : null, closes_in_seconds: null, last_at: null, lines: [], open: true, ...extra });
    const list = [sess(IDS.work, 'LUNCH-19', 'Auto-heal the order list', 'working', 'Working'), sess(IDS.manager, '', 'Manager', 'idle', 'Idle', { kind: 'manager', pinned: true })];
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
        if (!st.delta || 'sessions' in into) into.sessions = [...(into.sessions || []), { id: IDS.manager, kind: 'manager', title: 'Manager', open: true }];
      }
      route.fulfill({ response: res, json: st });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: list } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { if (!sessionStorage.getItem('cols.once')) { sessionStorage.setItem('cols.once', '1'); Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } } catch (e) { /* none */ } });

    const was = page.viewportSize();
    const settle = () => page.waitForTimeout(500);
    const shots = process.env.COLUMNS_SHOTS || '';
    const picture = async name => { if (shots) await page.screenshot({ path: `${shots}/${name}.png` }); };
    const problems = [], seen = [];

    // One column, where the page stands now and then at the column's own end: `q` is the column, `lastQ` its last
    // line. The floor is where the bars at the bottom begin (the Live bar or panel, on a phone the tab bar too).
    const look = ([q, lastQ, toEnd]) => page.evaluate(([q, lastQ, toEnd]) => {
      const col = document.querySelector(q);
      if (!col || !col.getClientRects().length) return null;
      const scroller = document.scrollingElement;
      if (toEnd) col.scrollTop = col.scrollHeight;
      const tops = ['#live-dock', '#tabbar'].map(s => document.querySelector(s)).filter(n => n && n.getClientRects().length).map(n => n.getBoundingClientRect().top).filter(t => t > innerHeight / 2);
      const pad = parseFloat(getComputedStyle(document.body).getPropertyValue('--live-pad')) || 0;
      // a sheet (Properties on a phone) lies over the bars: its floor is the window's own end
      const sheet = getComputedStyle(col).position === 'fixed';
      const floor = sheet ? innerHeight : Math.round(Math.min(innerHeight - pad, ...tops));
      const c = col.getBoundingClientRect();
      const end = [...col.querySelectorAll(lastQ)].filter(n => n.getClientRects().length).pop();
      const e = end ? end.getBoundingClientRect() : null;
      // is the last line the thing a person sees at its place (nothing lying over it)?
      const hit = e ? document.elementFromPoint(Math.round((e.left + e.right) / 2), Math.round(e.bottom - 3)) : null;
      return { w: innerWidth, h: innerHeight, mode: window.LiveLayer && window.LiveLayer.mode, pad, floor, pageY: Math.round(scroller.scrollTop),
        top: Math.round(c.top), bottom: Math.round(c.bottom), own: col.scrollHeight - col.clientHeight, at: Math.round(col.scrollTop),
        end: e ? Math.round(e.bottom) : null, covered: !!(hit && !col.contains(hit)), by: hit && !col.contains(hit) ? (hit.id || hit.className || hit.tagName).toString().slice(0, 40) : '',
        sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth };
    }, [q, lastQ, toEnd]);
    const judge = (where, r, { whole }) => {
      seen.push({ where, ...r });
      if (!r) { problems.push(where + ': the column is not on the page'); return; }
      // the column keeps a least height (200 px) so a big panel never squeezes it to nothing: then the page scrolls
      // it clear, which the second look checks
      if (whole && r.bottom > r.floor + 1 && r.bottom - r.top > 201) problems.push(`${where}: the column runs ${r.bottom - r.floor} px under the bar (${r.bottom} > ${r.floor})`);
      if (!whole && r.bottom > r.floor + 1) problems.push(`${where}: the column still runs ${r.bottom - r.floor} px under the bar with the page scrolled to its end`);
      if (!whole && (r.end == null || r.end > r.floor + 1)) problems.push(`${where}: its last line cannot be scrolled above the bar (${r.end} > ${r.floor})`);
      if (!whole && r.covered) problems.push(`${where}: its last line lies under ${r.by}`);
      if (r.sideways > 1) problems.push(`${where}: the window scrolls sideways by ${r.sideways} px`);
    };
    // the page scrolled to its end: the column then stands where it sticks
    const pageEnd = async () => { await page.evaluate(() => window.scrollTo(0, document.scrollingElement.scrollHeight)); await settle(); };
    const place = async mode => {
      await page.evaluate(m => window.LiveLayer.place(m), mode);
      await page.locator(`#live-dock[data-mode="${mode}"]`).waitFor({ timeout: 10000 });
      await settle();
    };

    await page.setViewportSize({ width: 1440, height: 900 });
    await open('#home');
    await until(s => made.slice(1).every(id => (s.review?.cards || []).some(c => c.id === 'core:review:' + id)), 'seven results wait for review', 120);
    await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
    await page.evaluate(id => window.LiveLayer.open(id), IDS.manager);
    await page.locator('#live-dock .live-pane').first().waitFor({ timeout: 15000 });

    const RAIL = ['#ticket-rail-' + long, '.rail-stamp, dl > div, .rail-group, p, section'];
    const SIDE = ['.review-side[data-key="review-side"]', '[data-review-row], [data-review-group], button'];
    for (const mode of ['bar', 'bottom']) {
      for (const [w, h] of SIZES) {
        await page.setViewportSize({ width: w, height: h });
        await place(mode);
        // the ticket: its Properties column where the page opens, then at the column's end
        await open('#ticket/' + long);
        await page.locator(RAIL[0]).waitFor();
        await page.evaluate(() => window.scrollTo(0, 0));
        await settle();
        const at = `ticket at ${w} with the Live ${mode === 'bar' ? 'bar' : 'panel at the bottom'}`;
        judge(at + ', page not scrolled', await look([...RAIL, false]), { whole: true });
        await picture(`ticket-${w}-${mode}-top`);
        await pageEnd();
        judge(at + ', column at its end', await look([...RAIL, true]), { whole: false });
        await settle();
        await picture(`ticket-${w}-${mode}-end`);
        // Review: the list beside the card with every card, where the page opens, then at the list's end
        await open('#review');
        await page.locator('.review-side [data-review-row]').first().waitFor();
        await page.locator('.review-side').getByRole('button', { name: /^All / }).click();
        await page.evaluate(() => window.scrollTo(0, 0));
        await settle();
        const rv = `Review at ${w} with the Live ${mode === 'bar' ? 'bar' : 'panel at the bottom'}`;
        judge(rv + ', page not scrolled', await look([...SIDE, false]), { whole: true });
        await picture(`review-${w}-${mode}-top`);
        await pageEnd();
        judge(rv + ', list at its end', await look([...SIDE, true]), { whole: false });
        await settle();
        await picture(`review-${w}-${mode}-end`);
        await page.locator('.review-side').getByRole('button', { name: 'First five' }).click();
      }
    }

    // a phone with the Live bar and the tab bar: Properties is a sheet (Actions › Properties); its end must be readable
    await place('bar');
    await page.setViewportSize({ width: 390, height: 844 });
    await open('#ticket/' + long);
    await settle();
    await page.getByRole('button', { name: 'Actions' }).or(page.locator('summary', { hasText: 'Actions' })).first().click();
    await page.locator(`[data-key="props-open-${long}"]`).click();
    await page.locator(RAIL[0] + '[data-open=true]').waitFor();
    await settle();
    await picture('ticket-390-bar-top');
    judge('ticket at 390 with the Live bar, Properties at its end', await look([...RAIL, true]), { whole: false });
    await settle();
    await picture('ticket-390-bar-end');
    await page.keyboard.press('Escape');

    if (process.env.COLUMNS_REPORT) fs.writeFileSync(process.env.COLUMNS_REPORT, JSON.stringify({ problems, seen }, null, 1));
    await page.setViewportSize(was);
    await settle();
    must(!problems.length, problems.length + ' column' + (problems.length === 1 ? '' : 's') + ' under a bar:\n' + problems.join('\n'));
    }
  },
};
