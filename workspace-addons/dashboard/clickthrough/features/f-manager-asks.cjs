// The Manager's questions in Live (ORCH-4704): it said "Needs you" with nothing to read or answer, because its questions
// sit on its hidden ticket. Now its tile says the newest question, its pane shows every open one (a plan with its
// words), and one click answers. No helper runs here: the page's state says the Manager is on, with the questions orch
// keeps for it; the answers are real and are read back from orch.
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const NEWEST = 'Start the price list first?';

module.exports = {
  name: 'Focus: the Manager shows what it needs you for, answered there',
  covers: ['answer'],
  async run({ page, open, act, must, python, orch, shot }) {
    const made = python(`
from pathlib import Path
from orch import tickets
print("ID=" + tickets.ensure_manager(Path.cwd(), "human:test"))
`);
    const id = (/ID=(t_[A-Za-z0-9]+)/.exec(String(made)) || [])[1];
    must(id, 'no Manager was made');
    const plan = 'plan-for-this-week.md';
    python(`
from pathlib import Path
Path("${plan}").write_text("# This week\\n\\n- Finish the price list\\n- Then the summer menu\\n")
`);
    orch('ask', id, 'Work in this order this week?', '--plan', plan, '--then', 'start the work in this order');
    orch('ask', id, NEWEST, '--option', 'Yes, start it', '--option', 'Later');
    const read = () => JSON.parse((/JSON=(.*)/.exec(String(python(`
import json, sys
from pathlib import Path
from orch import tickets
t = tickets.load(Path.cwd(), sys.argv[1])
print("JSON=" + json.dumps([{**q, "digest": tickets.question_digest(q)} for q in t["questions"]]))
`, id))) || [])[1]);
    let asked = read();
    const waits = () => asked.filter(q => q.answer == null);
    // No Manager runs here, so its row in orch never changes and a changes-only answer leaves `sessions` out: put it in
    // every changed answer, the click's own too, as orch does for a Manager that runs (ORCH-4773).
    let rows = [];
    const standIn = async (route, answered) => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      if (answered) asked = read();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
        if (!st.delta || 'sessions' in into) rows = (into.sessions || []).filter(s => s.id !== id);
        into.sessions = [...rows, { id, kind: 'manager', title: 'Manager', open: true, questions: waits() }];
      }
      route.fulfill({ response: res, json: st });
    };
    await page.route(/\/api\/state(\?.*)?$/, route => standIn(route, false));
    await page.route(/\/api\/act$/, route => standIn(route, true));
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [{
      id, key: '', title: 'Manager', kind: 'manager', name: null, pinned: true, parent: null, small: [], open: true,
      status: waits().length ? 'needs-you' : 'idle', word: waits().length ? 'Needs you' : 'Idle', detail: waits().length ? 'Your answer' : '',
      question: waits().length ? waits()[waits().length - 1].text : null, waiting_on: [], tool: 'Helper', model: 'Sonnet', mode: 'live',
      opened_at: null, open_seconds: 600, idle_seconds: 60, closes_in_seconds: null, last_at: null, lines: ['All pull requests are covered.'] }] } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));
    await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });

    const was = page.viewportSize();
    await open('#home');
    await page.waitForFunction(() => window.LiveLayer && window.LiveSessions?.ready, null, { timeout: 15000 });
    await page.evaluate(x => window.LiveLayer.open(x), id);
    const stack = page.locator(`#live-dock .live-pane:has([data-live-body="${id}"]) [data-live-ask]`);
    await stack.locator('.live-pin').first().waitFor({ timeout: 20000 });
    must(await stack.locator('.live-pin').count() === 2, 'the pane does not show both open questions');
    must((await stack.locator('.live-ask-q').first().innerText()).trim() === NEWEST, 'the newest question is not on top');
    must(/Finish the price list/.test(await stack.locator('.live-ask-doc').innerText()), 'the plan has no words to read');
    must(await stack.locator('a[href^="#ticket/"]').count() === 0, 'a link leads to a ticket page the Manager does not have');
    for (const [w, h] of [[1280, 800], [1920, 1080], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      await stack.locator('.live-pin').first().waitFor({ timeout: 15000 });
      await page.waitForTimeout(400);
      must(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth) <= 1, `${w}: the page scrolls sideways`);
    }
    await page.setViewportSize(was);
    await shot('stack');

    await act('answer', () => stack.locator('[data-key="live-ask-option-0"]').click());
    asked = read();
    must(asked.find(q => q.text === NEWEST)?.answer === 'Yes, start it', 'orch did not keep the answer');
    await page.waitForFunction(([x, words]) => {
      const box = document.querySelector(`#live-dock .live-pane:has([data-live-body="${x}"]) [data-live-ask]`);
      return box && !box.textContent.includes(words) && box.textContent.includes('Work in this order');
    }, [id, NEWEST], { timeout: 20000 });
  },
};
