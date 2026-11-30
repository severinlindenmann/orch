// ORCH-2627: on the phone the Tickets list wraps a title to two lines (with …) instead of one.
// FX-02 improved (owner, 28 Nov): "do we need to cut the title at some point? right now e.g. in the demo PIL-8 is
// really long and makes the full table long and adds a scroll bar". A long ticket title never widens a table, list,
// board or card row and never makes anything scroll sideways: every row that names a ticket cuts its title on one
// line with '…' (two lines where a decision says so: Board cards, Home's Finished outcome), keeps the full title in
// its tooltip, and the ticket page itself shows it whole. Checked with the demo's 199-character title (PIL-8) on
// Home, the Tickets list / Board / compact list, Review, the epic's sub-ticket rows, the ticket itself and a Focus
// session named after it, at 1440 and 1920, beside the Focus panel at 40 % with the menu open and closed, and at 390.
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const LONG = 'Prüfen, ob die Kühlschränke in allen drei Filialen (Luzern Altstadt, Kriens und Emmen) die neuen Hygieneregeln '
  + 'für Milchprodukte erfüllen und ob die Wartungsverträge für 2027 verlängert werden müssen';
const LIVE = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
  dashboard: { label: 'Focus', icon: 'target', order: 20 } };
const SESSION = 't_longtitle1';
// LONG_TITLE_SHOTS=<dir>: a picture of every page in every layout; LONG_TITLE_REPORT=<file>: every problem (the run prints only the first)

/** What a long title does to the page as drawn now (run in the page with the title's first words). */
const MEASURE = head => {
  const main = document.querySelector('main');
  if (!main) return { problems: ['no page'], seen: 0 };
  const problems = [], doc = document.documentElement;
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const where = e => { const row = e.closest('tr, li, a, .card, [data-key]'); return (row && (row.dataset.key || row.className || row.tagName) || e.tagName).toString().slice(0, 50); };
  if (doc.scrollWidth > doc.clientWidth + 1) problems.push(`the window scrolls sideways by ${doc.scrollWidth - doc.clientWidth} px`);
  // every box that names the ticket by its title: the smallest element whose own text holds the title's first words
  const roots = [main, ...document.querySelectorAll('#live-dock')];
  const hits = [];
  for (const root of roots) {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) if (n.nodeValue.includes(head) && n.parentElement && seen(n.parentElement)) hits.push([root, n.parentElement]);
  }
  for (const [root, e] of hits) {
    if (e.closest('.sr-only')) continue;  // words for screen readers only: never drawn
    // the area it must stay in: the page, or the Focus panel / bar it sits in
    const area = (e.closest('.live-panel, .live-bar') || root).getBoundingClientRect();
    // what a person sees of it: its box, clipped by every box around it that hides what overflows
    const r = e.getBoundingClientRect();
    let right = r.right;
    for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) if (getComputedStyle(p).overflowX !== 'visible') right = Math.min(right, p.getBoundingClientRect().right);
    if (right > area.right + 1) problems.push(`the title in ${where(e)} reaches ${Math.round(right - area.right)} px past the page area`);
    // a box between the title and the page that scrolls sideways because of the title (the table's scroll bar)
    for (let p = e.parentElement; p && p !== root.parentElement; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX;
      if ((o === 'auto' || o === 'scroll') && p.scrollWidth > p.clientWidth + 1) { problems.push(`${where(e)}: ${p.tagName.toLowerCase()}.${String(p.className).split(' ')[0]} scrolls sideways by ${p.scrollWidth - p.clientWidth} px`); break; }
    }
    // shown whole on purpose: the ticket's own heading, its question, a field being edited
    const whole = e.closest('h1, .ticket-head, .next-step, .qcard, .question, [contenteditable], textarea, .live-term');
    // the box that cuts it (one line with …, or a line clamp), if any
    let box = null;
    // (text-overflow does nothing on an inline box: such a title is cut hard, without …)
    for (let p = e, i = 0; p && p !== root && i < 4; p = p.parentElement, i++) { const c = getComputedStyle(p); if (c.display !== 'inline' && (c.textOverflow === 'ellipsis' || (c.webkitLineClamp && c.webkitLineClamp !== 'none'))) { box = p; break; } }
    // cut off by a box around it with no … (the row wider than its card, a clipped inline title)
    // (a line clamp around a line that never wraps clips it hard too: the … needs text-overflow on that line)
    const dots = box && (getComputedStyle(box).textOverflow === 'ellipsis' || getComputedStyle(e).whiteSpace !== 'nowrap');
    if (!dots && right < r.right - 2 && !whole) problems.push(`the title in ${where(e)} is cut off without …`);
    // the row reaches past the card that holds it: what follows the title (its state) is hidden
    const row = e.closest('.card-row, .list-row, .short-row, tr, .ticket-tile'), holder = row && row.parentElement && row.parentElement.closest('.card, .ticket-tile, .table-wrap');
    if (row && holder && row.getBoundingClientRect().right > holder.getBoundingClientRect().right + 1) problems.push(`the row of the title in ${where(e)} is wider than its card by ${Math.round(row.getBoundingClientRect().right - holder.getBoundingClientRect().right)} px`);
    const s = getComputedStyle(box || e), line = parseFloat(s.lineHeight) || parseFloat(s.fontSize) * 1.4;
    // the text's own height: the padding and the transparent border that make a touch target around a title are not lines (ORCH-2627)
    const tall = (box || e).getBoundingClientRect().height - (parseFloat(s.paddingTop) || 0) - (parseFloat(s.paddingBottom) || 0) - (parseFloat(s.borderTopWidth) || 0) - (parseFloat(s.borderBottomWidth) || 0);
    if (!whole && tall > line * 2 + 6) problems.push(`the title in ${where(e)} takes ${Math.round(tall / line)} lines`);
    if (box && (box.scrollWidth > box.clientWidth + 1 || box.scrollHeight > box.clientHeight + 1)) {
      // the title comes first in its row: the pieces beside it give way before it shrinks to "P…"
      if (box.clientWidth < 96) problems.push(`the title in ${where(e)} keeps only ${box.clientWidth} px`);
      let tip = null;
      for (let p = e; p && p !== root; p = p.parentElement) if (p.getAttribute('title')) { tip = p.getAttribute('title'); break; }
      if (!tip || !tip.includes(head)) problems.push(`the cut title in ${where(e)} has no tooltip with the full title`);
    }
  }
  return { problems, seen: hits.length };
};

module.exports = {
  name: 'Long title: a 199-character ticket title is cut on one line with … and a tooltip, nothing scrolls sideways, in every layout',
  covers: ['page:tickets'],
  async run({ page, open, settle, must, orch, orchAsPerson, until }) {
    const epic = idOf(orch('ticket', 'new', 'Kühlschränke: alle Filialen', '--epic'));
    const long = idOf(orch('ticket', 'new', LONG, '--parent', epic));
    orch('check', 'add', long, 'Filialen anrufen');
    orch('ask', long, LONG + '?', '--option', 'Ja', '--option', 'Nein', '--recommend', 'Ja');
    const result = idOf(orchAsPerson('ticket', 'new', 'Bericht: ' + LONG.slice(0, 190)));
    orchAsPerson('ticket', 'status', result, 'review');
    await page.setViewportSize({ width: 1440, height: 900 });
    await open('#home');
    await until(s => [epic, long, result].every(id => (s.tickets || []).some(t => t.id === id)), 'the long tickets');

    const sess = { id: SESSION, key: long, title: LONG, kind: 'agent', name: null, pinned: true, parent: null, small: [], status: 'idle', word: 'Open',
      detail: '', waiting_on: [], question: null, tool: '', model: '', mode: 'live', opened_at: null, open_seconds: 600, idle_seconds: 180, closes_in_seconds: null,
      last_at: null, lines: [], open: true };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      const into = st.delta ? st.set : st;
      if (!st.unchanged && into) {
        if (!st.delta || 'addons' in into) into.addons = [...(into.addons || []).filter(a => a.name !== LIVE.name), LIVE];
        if (!st.delta || 'settings' in into) into.settings = { ...(into.settings || {}), focus_preview_on: true };
        if (!st.delta || 'sessions' in into) into.sessions = [...(into.sessions || []), { id: SESSION, kind: 'agent', key: long, title: LONG, open: true }];
      }
      route.fulfill({ response: res, json: st });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, groups: [], now: new Date().toISOString(), sessions: [sess] } }));
    await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: [] } }));
    await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Focus</title><main>Focus</main>' }));

    const head = LONG.slice(0, 26);
    const pages = [['home', '#home'], ['list', '#tickets?layout=list'], ['board', '#tickets?layout=board'], ['review', '#review'],
      ['epic', '#ticket/' + epic], ['ticket', '#ticket/' + long]];
    const problems = [], counted = {};
    const look = async (where, name, hash) => {
      await page.evaluate(x => { location.hash = x; }, hash);
      await settle();
      await page.waitForTimeout(300);
      const m = await page.evaluate(MEASURE, head);
      for (const p of m.problems) problems.push(`${where} ${name}: ${p}`);
      counted[name] = Math.max(counted[name] || 0, m.seen);
      if (process.env.LONG_TITLE_SHOTS) await page.screenshot({ path: `${process.env.LONG_TITLE_SHOTS}/${where.replace(/ /g, '-')}-${name}.png` });
    };
    const was = page.viewportSize();
    // plain window: 1440, 1920 and the phone
    for (const [w, h] of [[1440, 900], [1920, 1080], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      await open('#home');
      await page.evaluate(() => { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); });
      await page.reload(); await settle();
      for (const [name, hash] of pages) await look(`${w}`, name, hash);
    }
    // beside the Focus panel at 40 %, menu open and closed (the session is named after the long ticket)
    for (const [w, h] of [[1440, 900], [1920, 1080]]) {
      await page.setViewportSize({ width: w, height: h });
      for (const nav of ['wide', 'rail']) {
        await open('#home');
        await page.evaluate(([id, width, side]) => {
          /* eslint-disable no-undef */
          localStorage.setItem(liveLayerKey(String(state.workspace || '')), JSON.stringify({ mode: 'right', last: 'right', back: 'right', width, panes: [id], cur: id }));
          localStorage.setItem('orch.nav.side', side);
          /* eslint-enable no-undef */
        }, [SESSION, Math.round(w * 0.4), nav]);
        await page.reload(); await settle();
        await page.locator('#live-dock .live-panel[data-mode="right"]').waitFor({ timeout: 15000 });
        for (const [name, hash] of pages) await look(`${w} split ${nav === 'wide' ? 'menu open' : 'menu closed'}`, name, hash);
      }
    }
    await page.setViewportSize(was);
    await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0 || k === 'orch.nav.side').forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
    // the title really was on each page (a check that finds nothing proves nothing)
    if (process.env.LONG_TITLE_REPORT) require('fs').writeFileSync(process.env.LONG_TITLE_REPORT, problems.join('\n'));
    for (const [name] of pages) must(counted[name] > 0, `the long title was not on ${name} at all`);
    must(!problems.length, `${problems.length} places where the long title does not fit:\n  ${problems.join('\n  ')}`);
  },
};
