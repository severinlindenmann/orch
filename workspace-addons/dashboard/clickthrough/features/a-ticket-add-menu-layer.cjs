// O-08 improved (owner, 28 Nov, after clicking the preview: "it's still buggy, like a scroll bar and then hidden menu
// behind if you click add"). Cause: the Properties column scrolls by itself (master .rail-sheet, overflow-y:auto), and
// the + Add menu was drawn inside it, so the column cut the menu off and grew a scroll bar. Now the menu opens in the top
// layer (kit details.menu-layer). Checked here in every layout the owner uses: 1440 and 1920, the Live bar at the
// bottom, the Focus panel at 40 % on the right with the side menu open and closed, a ticket with many properties (the
// button low in the column), and 390: the menu is wholly in the window and above the Live bar, nothing covers it, the
// column gets no scroll bar from it, and a pick from it still works.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const SESSION = 't_addmenu01';

/** the open + Add menu, as a person sees it (run in the page) */
const LOOK = tid => {
  const d = document.querySelector(`[data-key="props-add-${tid}"]`), pop = d && d.querySelector('.menu-pop');
  if (!d || !pop || !d.open) return { open: false };
  const r = pop.getBoundingClientRect(), rail = document.getElementById('ticket-rail-' + tid);
  const pad = parseFloat(getComputedStyle(document.body).getPropertyValue('--live-pad')) || 0;
  const bar = [...document.querySelectorAll('[data-toast-clear]')].map(n => n.getBoundingClientRect()).filter(b => b.width && b.height && b.top > innerHeight / 2)
    .reduce((m, b) => Math.min(m, b.top), innerHeight - pad);
  // every corner and the middle of the menu: the top element there belongs to the menu (nothing lies over it)
  const pts = [[r.left + 6, r.top + 6], [r.right - 6, r.top + 6], [r.left + 6, r.bottom - 6], [r.right - 6, r.bottom - 6], [(r.left + r.right) / 2, (r.top + r.bottom) / 2]];
  const covers = pts.map(([x, y]) => { const n = document.elementFromPoint(x, y); return pop.contains(n) ? null : {x, y, tag:n?.tagName, cls:n?.className}; }).filter(Boolean);
  const covered = covers.length;
  const s = d.querySelector('summary').getBoundingClientRect(), onButton = d.querySelector('summary').contains(document.elementFromPoint(s.left + s.width / 2, s.top + s.height / 2));
  return { open: true, layer: pop.matches(':popover-open'), top: Math.round(r.top), bottom: Math.round(r.bottom), left: Math.round(r.left), right: Math.round(r.right),
    w: innerWidth, h: innerHeight, floor: Math.round(bar), covered, covers, onButton, inner: pop.scrollHeight > pop.clientHeight + 1,
    railScroll: rail ? rail.scrollHeight - rail.clientHeight : 0, sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth };
};

module.exports = {
  name: 'Ticket page: + Add in Properties opens wholly in view, on top, above the Live bar, in every layout',
  covers: ['ticket.edit', 'page:ticket'],
  async run({ page, open, settle, act, must, orch }) {
    const few = idOf(orch('ticket', 'new', 'Order the name badges'));
    const many = idOf(orch('ticket', 'new', 'Plan the team day with every property set'));
    const part = idOf(orch('ticket', 'new', 'Team day in June'));
    orch('ticket', 'edit', many, '--owner', 'Anna', '--due', '2026-12-20', '--done-when', 'Everyone has a seat, the room is booked and the menu is chosen.');
    orch('ticket', 'edit', many, '--parent', part);
    orch('ticket', 'edit', many, '--priority', 'high');
    for (const n of [1, 2, 3, 4]) orch('ref', 'add', many, 'https://example.com/team-day/' + n, '--title', 'Venue offer ' + n);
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
    const problems = [];
    const check = async (tid, where) => {
      await open('#ticket/' + tid); await settle(); await page.waitForTimeout(300);
      const narrow = await page.evaluate(() => window.matchMedia('(max-width:1099px)').matches || document.body.hasAttribute('data-live-narrow'));
      // narrow: Properties is a sheet behind a button (or under the page beside the panel); open the sheet first when it is one
      // (Actions › Properties, ORCH-2155)
      if (narrow && !(await page.locator(`[data-key="props-add-${tid}"] > summary`).isVisible())) {
        await page.getByRole('button', { name: 'Actions' }).or(page.locator('summary', { hasText: 'Actions' })).first().click();
        await page.locator(`[data-key="props-open-${tid}"]`).click();
        await page.waitForTimeout(250);
      }
      const summary = page.locator(`[data-key="props-add-${tid}"] > summary`);
      await summary.scrollIntoViewIfNeeded();
      const before = await page.evaluate(id => { const r = document.getElementById('ticket-rail-' + id); return r ? r.scrollHeight - r.clientHeight : 0; }, tid);
      await summary.click();
      await page.waitForTimeout(250);
      const m = await page.evaluate(LOOK, tid);
      const at = where + ': ';
      if (!m.open) { problems.push(at + 'the menu did not open'); return; }
      if (!m.layer) problems.push(at + 'the menu is not in the top layer');
      if (m.top < 0 || m.left < 0 || m.right > m.w || m.bottom > m.h) problems.push(at + `the menu reaches out of the window ${JSON.stringify(m)}`);
      if (m.bottom > m.floor + 1) problems.push(at + `the menu reaches under the Live bar (${m.bottom} > ${m.floor})`);
      if (m.covered) problems.push(at + `something lies over the menu at ${m.covered} of 5 points: ${JSON.stringify(m)}`);
      if (!m.onButton) problems.push(at + 'the menu lies over its own + Add button');
      if (m.railScroll > Math.max(before, 0) + 1) problems.push(at + `the column grew a scroll bar (${before} -> ${m.railScroll})`);
      if (m.sideways > 1) problems.push(at + `the window scrolls sideways by ${m.sideways} px`);
      if (process.env.ADD_MENU_SHOTS) await page.screenshot({ path: `${process.env.ADD_MENU_SHOTS}/${where.replace(/[^a-z0-9]+/gi, '-')}.png` });
      await page.keyboard.press('Escape');
      if (await page.evaluate(id => document.querySelector(`[data-key="props-add-${id}"]`)?.open, tid)) problems.push(at + 'Esc did not close the menu');
      if (narrow && await page.locator(`[data-key="props-close-${tid}"]:visible`).count()) await page.locator(`[data-key="props-close-${tid}"]`).click();
    };
    for (const [w, h] of [[1440, 900], [1920, 1080]]) {
      await layout(w, h, 'none', 'wide');
      await check(few, `${w} plain`); await check(many, `${w} plain many properties`);
      await layout(w, h, 'bar', 'wide');
      await check(few, `${w} Live bar`); await check(many, `${w} Live bar many properties`);
      for (const side of ['wide', 'rail']) {
        await layout(w, h, 'right', side);
        await check(many, `${w} Focus 40% menu ${side === 'wide' ? 'open' : 'closed'}`);
      }
    }
    await layout(390, 844, 'none', 'wide');
    await check(few, '390');
    await layout(1440, 900, 'none', 'wide');
    // the menu is a real menu still: a pick from it shows its row and opens its editor
    await open('#ticket/' + few); await settle();
    await page.locator(`[data-key="props-add-${few}"] > summary`).click();
    await page.locator(`[data-key="prop-add-owner-${few}"]`).click();
    must(await page.locator(`[data-key="prop-owner-${few}"]`).isVisible(), 'a pick from + Add (Owner) did not show its row');
    const box = page.locator(`#ticket-rail-${few}`).getByLabel('Owner', { exact: true });
    await box.fill('Beat');
    await act('ticket.edit', () => box.press('Enter'));
    await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0 || k === 'orch.nav.side').forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
    must(!problems.length, `${problems.length} problems with + Add:\n  ${problems.join('\n  ')}`);
  },
};
