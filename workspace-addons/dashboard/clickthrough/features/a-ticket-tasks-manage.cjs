// O-12 improved (owner, 28 Nov after clicking the preview: "the menu to manage the asks is not nice, maybe some more
// drag and drop, compacter, nicer to edit, feels overall not nice UX/UI"). On the Tasks tab: one line per task with its
// state (the tick) at the left; a row is dragged to its place (here to the very top, which takes one move per task
// above it); Alt+↑ moves a task with the keyboard and the keyboard stays on it; a click on the text edits it in place
// (Enter saves, Esc cancels); the one field at the bottom adds tasks one after the other; a quiet "…" removes one.
// Checked after a reload, and the rows fit at 1440 and 1920, above the Live bar, beside the Focus panel at 40 % (menu
// open and closed) and at 390, with nothing scrolling sideways.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const SESSION = 't_tasks0001';

module.exports = {
  name: 'Ticket page: tasks one line each, dragged to their place, edited in place, added at the bottom',
  covers: ['check.move', 'check.edit', 'check.add', 'check.remove', 'page:ticket'],
  async run({ page, open, settle, reload, act, must, orch }) {
    const tid = idOf(orch('ticket', 'new', 'Print the spring posters'));
    for (const c of ['Choose the paper', 'Send to the printer', 'Pick them up', 'Hang them in the shops']) orch('check', 'add', tid, c);
    orch('check', 'done', tid, 'c1', '--summary', 'Glossy A2, 120 g, ordered from the usual shop.', '--note', 'Paper chosen.');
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

    const tasks = async () => { await open('#ticket/' + tid + '?tab=tasks'); await settle(); await page.locator('#ticket-panel-tasks ol.tasks-list').waitFor(); };
    const order = () => page.locator('#ticket-panel-tasks .task-row .task-title').allInnerTexts().then(a => a.map(s => s.trim()));
    const row = name => page.locator('#ticket-panel-tasks .task-row', { hasText: name }).first();
    const until = async (ok, why) => { for (let i = 0; i < 40; i++) { if (ok(await order())) return; await page.waitForTimeout(250); } throw new Error(why + ': ' + (await order()).join(' | ')); };
    await page.setViewportSize({ width: 1440, height: 900 });
    await tasks();
    // the list shows as soon as the ticket has one task; on a busy runner the page can still hold an older copy of the
    // ticket with only some of the four (ORCH-2867: measured 2 rows, then 0 on the retry), so wait for all four first
    await page.waitForFunction(() => document.querySelectorAll('#ticket-panel-tasks .task-row .task-title').length === 4, null, { timeout: 15000 });

    // one line per task, the state at the left
    const shape = await page.evaluate(() => [...document.querySelectorAll('#ticket-panel-tasks .task-row')].map(r => {
      const tick = r.querySelector('.task-check').getBoundingClientRect(), title = r.querySelector('.task-title').getBoundingClientRect();
      return { h: Math.round(r.getBoundingClientRect().height), tickLeft: tick.right <= title.left, grip: !!r.querySelector('.menu-grip'), drag: r.querySelector('.menu-grip')?.getAttribute('draggable') };
    }));
    must(shape.length === 4 && shape.every(s => s.h <= 48), 'a task row is more than one line: ' + JSON.stringify(shape));
    must(shape.every(s => s.tickLeft && s.grip && s.drag === 'true'), 'a row lacks the tick at the left, its grip or dragging: ' + JSON.stringify(shape));
    // ORCH-4519: a row is dragged by its grip only, so the words of a task can be marked with the mouse
    must(await page.evaluate(() => !document.querySelector('#ticket-panel-tasks .task-row[draggable="true"]')), 'a whole task row is draggable: its words cannot be marked');
    must(/Glossy A2/.test(await row('Choose the paper').innerText()), 'the done task does not show what came out on its line');

    // drag "Hang them in the shops" to the very top
    await row('Hang them in the shops').locator('.menu-grip').dragTo(row('Choose the paper'), { targetPosition: { x: 40, y: 3 } });
    await until(o => o[0] === 'Hang them in the shops', 'the dragged task is not on top');
    await reload(); await tasks();
    must((await order()).join('|') === 'Hang them in the shops|Choose the paper|Send to the printer|Pick them up', 'after a reload the order is ' + (await order()).join(' | '));
    // drag one down, below another (the lower half of the last row)
    await settle(); await page.waitForTimeout(500);
    const low = await row('Pick them up').boundingBox();
    await row('Choose the paper').locator('.menu-grip').dragTo(row('Pick them up'), { targetPosition: { x: 40, y: Math.round(low.height) - 4 } });
    await until(o => o.indexOf('Choose the paper') === 3, 'the task dragged below the last is not last');

    // the keyboard: Alt+↑ on a title moves it, and the keyboard stays on it
    await row('Pick them up').locator('.task-title-btn').focus();
    await act('check.move', () => page.keyboard.press('Alt+ArrowUp'));
    await until(o => o.indexOf('Pick them up') === 1, 'Alt+↑ did not move the task up');
    await page.waitForTimeout(300);
    must(/Pick them up/.test(await page.evaluate(() => document.activeElement?.textContent || '')), 'after Alt+↑ the keyboard is not on the moved task');

    // edit in place: Esc goes back, Enter saves
    await row('Send to the printer').locator('.task-title-btn').click();
    const box = page.locator('#ticket-panel-tasks input.task-edit');  // the row's text is in the field now
    await box.fill('Something else');
    await box.press('Escape');
    must(!(await page.locator('#ticket-panel-tasks input.task-edit').count()) && (await order()).includes('Send to the printer'), 'Esc did not go back to the old text');
    await row('Send to the printer').locator('.task-title-btn').click();
    await page.locator('#ticket-panel-tasks input.task-edit').fill('Send to the print shop');
    await act('check.edit', () => page.locator('#ticket-panel-tasks input.task-edit').press('Enter'));
    await until(o => o.includes('Send to the print shop'), 'the edited text did not show');

    // add at the bottom, two in a row (the field keeps the keyboard)
    const add = page.locator('#ticket-panel-tasks').getByLabel('Add a task');
    must(await add.isVisible(), 'the add field is not there');
    await add.fill('Take a photo');
    await act('check.add', () => add.press('Enter'));
    await page.keyboard.type('Tell Anna');
    await act('check.add', () => page.keyboard.press('Enter'));
    await until(o => o.slice(-2).join('|') === 'Take a photo|Tell Anna', 'the two new tasks are not at the end');

    // remove through the quiet "…"
    await row('Tell Anna').locator('summary[aria-label^="More for "]').click();
    must(await row('Tell Anna').locator('.menu-pop').evaluate(p => new Promise(ok => { let n = 0; const look = () => p.matches(':popover-open') || ++n > 20 ? ok(p.matches(':popover-open')) : setTimeout(look, 50); look(); })), 'the … menu is not in the top layer');
    await act('check.remove', () => row('Tell Anna').getByRole('menuitem', { name: 'Remove' }).click());
    await until(o => !o.includes('Tell Anna'), 'the removed task is still there');
    await reload(); await tasks();
    const final = await order();
    must(final.join('|') === 'Hang them in the shops|Pick them up|Send to the print shop|Choose the paper|Take a photo', 'after a reload: ' + final.join(' | '));

    // every layout: rows inside the page area, one line on a computer, nothing sideways
    const problems = [];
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
      await page.reload(); await settle(); await tasks(); await page.waitForTimeout(250);
      const m = await page.evaluate(() => {
        const main = document.querySelector('main').getBoundingClientRect();
        const rows = [...document.querySelectorAll('#ticket-panel-tasks .task-row')].map(r => r.getBoundingClientRect());
        return { out: rows.filter(r => r.right > main.right + 1 || r.left < main.left - 1).length, tall: Math.max(...rows.map(r => r.height)),
          sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth, w: innerWidth };
      });
      const at = `${w} ${mode}${mode === 'right' ? ' menu ' + (side === 'wide' ? 'open' : 'closed') : ''}: `;
      if (m.out) problems.push(at + m.out + ' rows reach past the page area');
      if (m.sideways > 1) problems.push(at + `the window scrolls sideways by ${m.sideways} px`);
      if (w > 720 && m.tall > 48) problems.push(at + `a row is ${Math.round(m.tall)} px tall (more than one line)`);
      if (process.env.TASKS_SHOTS) await page.screenshot({ path: `${process.env.TASKS_SHOTS}/${at.replace(/[^a-z0-9]+/gi, '-')}.png` });
    };
    for (const [w, h] of [[1440, 900], [1920, 1080]]) {
      await layout(w, h, 'none', 'wide'); await layout(w, h, 'bar', 'wide');
      await layout(w, h, 'right', 'wide'); await layout(w, h, 'right', 'rail');
    }
    await layout(390, 844, 'none', 'wide');
    await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0 || k === 'orch.nav.side').forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
    must(!problems.length, `${problems.length} layout problems on the Tasks tab:\n  ${problems.join('\n  ')}`);
  },
};
