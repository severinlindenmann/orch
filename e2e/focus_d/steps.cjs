// The click-through of the new Focus (draft D, ORCH-261): every feature as one numbered step with what to do, what
// must be seen and the picture to take at 1280, 1440, 1920 and 390 wide. Read by e2e/focus_d/clickthrough.cjs (runs it) and
// by workspace-addons/dashboard/tests/focus_d_clickthrough.test.js (checks the list is complete and CLICKTHROUGH.md is
// current). Source of truth for look and behaviour: the draft D mockup (mockup/focus/focus-v4d.html).
//
// A step is READY when it has `run` and no `waits`: the runner clicks it in the real dashboard and fails on a page
// error, a console error, sideways scroll or a thrown check. A step with `waits` is PENDING: it names the crew task that
// builds it and is listed, not run. When you build a feature: write its `run`, delete its `waits`, then
// `node e2e/focus_d/clickthrough.cjs --write-md` and commit both files.
//
// `draft` is the same step in the draft D mockup (its query string and optional clicks): `--target draft` takes the
// reference pictures there, so every built screen can be put beside the draft it must match.
'use strict';

const SIZES = [[1280, 800], [1440, 900], [1920, 1080], [390, 844]];  // 1440 and 390: the owner's widths for Focus (ORCH-816)

// The parts the owner listed for this click-through (ORCH-265). Every one must have at least one step.
const AREAS = ['start', 'wall', 'bar', 'layer', 'split', 'sessions', 'chat', 'message box', 'voice', '16 widgets',
  'terminal', 'motion', 'reduced motion', 'phone width'];

// The 16 result widget kinds of draft D (WG in focus-v4d.js), in its order.
const WIDGETS = ['Markdown', 'Text and logs', 'Code', 'JSON and YAML', 'Table', 'Web page', 'PDF', 'Picture',
  'Video and recording', 'Audio', 'Chart', 'Change', 'Pull request or issue link', 'Archive', 'Plain link', 'Unknown file'];

const T = {
  pages: 'Pages change without a full reload (crew task soft-pages)',
  bar: 'The bar under every page (crew task bar)',
  layer: 'The layer: bottom, right, full screen (crew task layer)',
  split: 'Split into one, two or three sessions (crew task split)',
  data: 'Live data for every session (crew task live-data)',
  wall: 'The wall (crew task wall)',
  pin: 'Pin and rename sessions (crew task pin-rename)',
  sessions: 'Start choice, earlier sessions and sessions without a ticket (crew tasks of the Wall and sessions stage)',
  chat: 'Chat (crew tasks of the Chat stage)',
  widgets: 'Result widgets and big overlay in the style guide (ORCH-263)',
  terminal: 'Terminal in the browser, after the security review and the owner\'s choice (Terminal stage)',
  look: 'Look and motion (Look and motion stage)',
};

// Checks the runner can use inside a step.
// Bring an element into view. The page draws itself again when new state arrives and may replace the element between
// finding it and scrolling to it ("Element is not attached to the DOM", ORCH-2396: step 21 in CI 46079433360 and
// again on 28 Nov): then it is found again, at most SCROLL_TRIES times. Any other error is the step's own.
const SCROLL_TRIES = 5;
async function scrollTo(page, sel, first = false) {
  for (let i = 1; ; i++) {
    try {
      const loc = page.locator(sel);
      return await (first ? loc.first() : loc).scrollIntoViewIfNeeded();
    } catch (e) {
      if (i >= SCROLL_TRIES || !/not attached to the DOM/.test(String(e && e.message))) throw e;
      await page.waitForTimeout(150);
    }
  }
}

async function noSideways(page) {
  const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  if (over > 1) throw new Error(`the page scrolls sideways by ${over} px`);
}

// The newest message of each chat in the layer is whole: inside the chat and above the message box; while a question
// waits, the question (its orange card, or its line when the card has no answers) is whole above the message box
// instead, and the chat scrolls under it (ORCH-1361).
async function newestWhole(page, where) {
  const look = () => page.evaluate(() => [...document.querySelectorAll('#live-dock .live-chat:not([hidden])')].map(chat => {
    // a waiting question is the newest thing: then it must be whole instead
    const ask = chat.closest('.live-pb')?.querySelector(':scope > :is([data-live-ask], [data-live-now][data-live-q]):not([hidden])');
    const last = ask || [...chat.children].filter(el => el.getClientRects().length).pop();
    if (!last) return null;
    const r = last.getBoundingClientRect(), c = chat.getBoundingClientRect();
    const box = chat.closest('.live-pb')?.querySelector(':scope > .live-msg'), pb = chat.closest('.live-pb').getBoundingClientRect();
    const bottom = Math.min(ask ? Infinity : c.bottom, pb.bottom, box ? box.getBoundingClientRect().top : Infinity), top = Math.max(ask ? -Infinity : c.top, pb.top);
    return r.top >= top - 1 && r.bottom <= bottom + 1 ? null : `"${last.innerText.trim().replace(/\s+/g, ' ').slice(0, 30)}" ${Math.round(r.top)}-${Math.round(r.bottom)} shown ${Math.round(top)}-${Math.round(bottom)}`;
  }).filter(Boolean));
  let cut = await look();
  for (let i = 0; cut.length && i < 15; i++) { await page.waitForTimeout(200); cut = await look(); }  // it follows after a resize
  if (cut.length) throw new Error(`${where}: the newest message is cut off: ${cut.join('; ')}`);
}

// No text in the layer is under 12 px or off the SX-2 type scale (size/line height), the terminal aside (ORCH-1361).
async function layerTextScale(page, where) {
  const off = await page.evaluate(() => {
    const scale = new Set(['28/36', '20/28', '16/24', '14/20', '13/18', '12/16']), out = new Set();
    const dock = document.getElementById('live-dock'); if (!dock) return [];
    const tw = document.createTreeWalker(dock, NodeFilter.SHOW_TEXT);
    while (tw.nextNode()) {
      const el = tw.currentNode.parentElement;
      if (!tw.currentNode.textContent.trim() || !el.getClientRects().length || el.closest('.term, pre, code, .sr-only')) continue;
      const cs = getComputedStyle(el), k = `${parseFloat(cs.fontSize)}/${parseFloat(cs.lineHeight) || cs.lineHeight}`;
      if (!scale.has(k)) out.add(`${k} "${el.textContent.trim().slice(0, 24)}"`);
    }
    // the words typed into a field and its placeholder are never under 12 px either
    for (const f of dock.querySelectorAll('input:not([type=hidden]), textarea')) {
      if (f.getClientRects().length && parseFloat(getComputedStyle(f).fontSize) < 12) out.add(`${getComputedStyle(f).fontSize} field "${f.placeholder || f.name}"`);
    }
    return [...out];
  });
  if (off.length) throw new Error(`${where}: text off the type scale: ${off.slice(0, 5).join(', ')}`);
}

// ORCH-1328: every pane of a session that waits on a question shows the orange card with its answer buttons (a split
// pane and the phone sheet showed only the bold words); nothing in a pane is cut by another part or runs out of it.
async function askCardsInPanes(page) {
  const waits = BAR_SESSIONS.filter(([s]) => s === 'wait').map(([, key]) => 't_bar' + key.slice(5));
  await page.waitForFunction(ids => [...document.querySelectorAll('#live-dock .live-pane')].filter(p => ids.includes(p.dataset.session))
    .every(p => p.querySelector('[data-live-ask]:not([hidden]) [data-key="live-ask-option-0"]')), waits, { timeout: 8000 })
    .catch(() => { throw new Error('a pane that waits on a question has no question card with answer buttons'); });
  const bad = await page.evaluate(ids => {
    const out = [], t = document.createElement('span');
    t.style.color = 'var(--needs-you)'; document.body.append(t);
    const orange = getComputedStyle(t).color; t.remove();
    const shown = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 ? r : null; };
    for (const p of document.querySelectorAll('#live-dock .live-pane')) {
      const name = p.dataset.session, card = p.querySelector('[data-live-ask]:not([hidden])');
      // ORCH-3274: open asks are a stack of cards without a frame around it; each card has the orange edge
      const edge = card && (card.querySelector(':scope > .live-pin') || card);
      if (ids.includes(name) && card && getComputedStyle(edge).borderTopColor !== orange) out.push(name + ': the question card is not orange');
      // ORCH-1568: the answer buttons show inside the pane, not scrolled away in a short split pane (fd-12 at 1280)
      if (ids.includes(name) && card) {
        const pb = p.querySelector('.live-pb[data-live-body]'), box = (pb || p).getBoundingClientRect();
        for (const b of card.querySelectorAll('[data-key^="live-ask-option-"]')) {
          const r = b.getBoundingClientRect(), cr = card.getBoundingClientRect();
          if (!(r.height > 0 && r.top >= cr.top - 1 && r.bottom <= cr.bottom + 1 && r.top >= box.top - 1 && r.bottom <= box.bottom + 1)) {
            const kids = pb ? [...pb.children].map(k => `${k.className || k.tagName}:${Math.round(k.getBoundingClientRect().height)}`).join(',') : '';
            out.push(name + `: an answer button of the question card is cut off (pane ${Math.round(box.height)} px: ${kids})`);
            break;
          }
        }
      }
      // ORCH-6731: the message box and Send are whole too, and the message box covers no button of the card
      if (ids.includes(name) && card) {
        const pb = p.querySelector('.live-pb[data-live-body]'), box = (pb || p).getBoundingClientRect(), under = p.querySelector('.live-msg');
        const parts = [under?.querySelector('textarea'), under?.querySelector('[type=submit]'), ...card.querySelectorAll('.live-ask-opts .btn')].filter(Boolean);
        if (parts.length < 3) out.push(name + ': the message box, Send or the answer buttons are missing');
        for (const el of parts) {
          const r = el.getBoundingClientRect(), what = el.matches('textarea') ? 'the message box' : `"${el.textContent.trim()}"`;
          const floor = under && !under.contains(el) ? under.getBoundingClientRect().top : box.bottom;
          if (r.width < (el.matches('textarea') ? 90 : 24) || r.height < 24 || r.top < box.top - 1 || r.bottom > floor + 1 || r.left < box.left - 1 || r.right > box.right + 1) {
            out.push(`${name}: ${what} is not whole (${Math.round(r.width)} px wide, ${Math.round(r.top - box.top)} to ${Math.round(r.bottom - box.top)} px, room ${Math.round(floor - box.top)} of ${Math.round(box.height)} px)`);
          }
        }
      }
      // ORCH-1616: the suggested answer looks the same in every pane; ORCH-1643: only with the helper's reason under
      // the question (draft D), otherwise no answer is highlighted
      if (ids.includes(name) && card) {
        const why = card.querySelector('[data-key="live-ask-why"]'), sug = card.querySelectorAll('[data-key^="live-ask-option-"].suggested').length;
        if (why && sug !== 1) out.push(name + ': the question gives a reason but no answer looks suggested');
        if (!why && sug) out.push(name + ': an answer looks suggested without the helper\'s reason');
        if (name === 't_bar238' && !why) out.push(name + ': the reason for the suggested answer is missing');
      }
      // the header is one row of icon buttons beside the title where it fits
      const head = p.querySelector('.live-ph'), title = head && shown(head.querySelector('.live-pt'));
      if (head?.dataset.compact !== undefined) for (const b of head.querySelectorAll('.live-ctl > .btn')) {
        const r = shown(b);
        if (r && b.querySelector('.live-word:not(.sr-only)')) out.push(name + ': a header button of a narrow pane shows its word');
        if (r && !(b.getAttribute('aria-label') || b.textContent.trim())) out.push(name + ': a header button has no name');
        if (r && !b.title) out.push(name + ': a header button has no tooltip');
        if (r && window.innerWidth > 720 && title && r.top >= title.bottom - 1) out.push(name + ': the header buttons wrap under the title');
      }
      // the empty-chat line and the chat are not covered by the message box
      const msg = p.querySelector('.live-msg'), chat = p.querySelector('[data-live-chat]:not([hidden])');
      const m = msg && shown(msg), c = chat && shown(chat);
      if (m && c && c.bottom > m.top + 1) out.push(name + `: the chat runs under the message box by ${Math.round(c.bottom - m.top)} px`);
      // nor does the pane have more than it can show: then the sticky message box covers the chat as soon as a line is a
      // little taller on another machine (ORCH-1457: 4 px to spare here, 36 px under the box on CI's Linux)
      const body = p.querySelector('.live-pb[data-live-body]');
      if (m && c && body && body.scrollHeight > body.clientHeight + 1) out.push(name + `: the pane has ${body.scrollHeight - body.clientHeight} px more than it shows`);
      const empty = chat?.querySelector('.live-chat-empty'), e = empty && shown(empty);
      if (e && c && (e.bottom > c.bottom + 1 || e.top < c.top - 1)) out.push(name + ': the line "No messages yet" is cut');
    }
    return out;
  }, waits);
  if (bad.length) throw new Error(bad.join('; '));
}

// At phone width the layer is a sheet over most of the screen (ORCH-1328): to tap something of the page under it a
// person minimises the sheet to the bar first, so the test does the same when the sheet covers the target.
async function tapAbove(page, sel) {
  await page.waitForSelector(sel, { timeout: 10000 });
  await page.$eval(sel, el => el.scrollIntoView({ block: 'center' }));
  const covered = await page.$eval(sel, el => { const r = el.getBoundingClientRect(), top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !!top && !el.contains(top) && !!top.closest('#live-dock'); });
  if (covered) {
    await page.click('#live-dock [data-key="live-pane-more"]');
    await page.click('[data-key="live-more-menu"] [data-live="place"][data-mode="bar"]');  // Where Focus sits: Bar only
    await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  }
  await page.click(sel);
}

async function mainHasText(page) {
  await page.waitForFunction(() => {
    const m = document.querySelector('main');
    return m && m.innerText.trim().length > 20 && !m.querySelector('.skeleton, [aria-busy=true]');
  }, null, { timeout: 20000 });
}

// Steps 2 and 3. The test dashboard reads files only, so it has no add-on list (that comes from the orch command): the
// steps add the live-session add-on to the page's state, as an updated workspace has it. Nothing else is set: Focus is
// the new Focus with no switch (ORCH-816). Everything else is the real page: the side bar, the address, Settings.
async function focusIsNew(page, dash) {
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    st.settings = { ...(st.settings || {}), addons: [...((st.settings || {}).addons || []).filter(a => a.name !== live.name), live] };
    route.fulfill({ response: res, json: st });
  });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  const link = page.locator('a[href="#addon/focus"]').first();
  await link.waitFor({ state: 'attached', timeout: 20000 });  // the side bar's Focus link (folded away at phone width)
  if (await link.isVisible()) await link.click(); else await page.evaluate(() => { location.hash = '#addon/focus'; });
  await page.waitForSelector('[data-key="live-next"]', { timeout: 10000 });
  if (await page.$('iframe.embed')) throw new Error('the old Focus page shows');
  if (/Preview|today.s Focus/.test(await page.textContent('main'))) throw new Error('Focus still says Preview or names an old Focus');
  await noSideways(page);
}

async function noPreviewSwitch(page) {
  await page.evaluate(() => { location.hash = '#settings/addons/focus'; });
  // the Typing switch is a plain row of the add-on's settings list (W-059: no "More settings")
  await page.waitForSelector('[data-key="addon-detail-typing-row"]', { timeout: 20000 });
  await page.waitForSelector('[data-key="addon-detail-typing"]', { timeout: 20000 });
  if (await page.$('[data-key="addon-detail-live-preview"]')) throw new Error('Focus settings still have a Preview switch');
  if (/Preview|today.s Focus/.test(await page.textContent('main'))) throw new Error('Focus settings still say Preview');
  await noSideways(page);
}

// Step 13. The page's state has the live-session add-on.
async function previewOn(page) {
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    route.fulfill({ response: res, json: st });
  });
}

// Step 9. The test dashboard has no running helpers, so the step gives the page draft D's 24 sessions (3 need you,
// 1 pinned, 3 working, 9 in line, 8 idle) as extra tickets in its state and as the answer of the live sessions API
// (/api/sessions, ORCH-359: the bar and the panes read it), with the live-session add-on. A pin or a name (session.pin /
// session.name, ORCH-361) is taken by a stand-in, as the real server keeps it in the workspace (this test page has no
// sign-in; the dashboard click-through f-session-pin-name sends them to the real server), and the stand-in list then
// carries it, as the real API does. Everything else is the real page: the bar, its fold, list and search.
const BAR_SESSIONS = [
  ['wait', 'ORCH-238', 'Add files and notes to a ticket'], ['wait', 'ORCH-201', 'Send the weekly summary'],
  ['wait', 'ORCH-214', 'New price list for the shop'], ['run', 'ORCH-228', 'Pages change without a full reload', 'pin'],
  ['run', 'ORCH-232', 'Insights and usage counts'], ['run', 'ORCH-235', 'Check the links on the help pages'],
  ['run', 'ORCH-240', 'Tidy the release notes'],
  ...['Search in the help pages', 'Export tickets to a table', 'Faster first page', 'Monthly report for sales',
    'Tidy the settings page', 'Spelling check in mails', 'New logo on every page', 'Calendar for the team',
    'Backup check every night'].map((t, i) => ['queue', 'ORCH-' + (205 + 2 * i), t]),
  ...['Survey for customers', 'Opening hours page', 'Newsletter for autumn', 'Price page for schools',
    'Photo page for the shop', 'Welcome mail', 'Order form', 'Holiday plan'].map((t, i) => ['idle', 'ORCH-' + (241 + i), t]),
];
// What the stand-in server kept: one pin to start with.
let barPrefs = { pins: { t_bar228: true }, names: {} };
let barState = {};
// Sessions a step ended (step 31): no run in the state, closed in the sessions list, as orch shows a helper that stopped.
let barEnded = new Set();
// Step 5 (ORCH-701): the tickets that wait carry their open question while barAsk is on, so the layer can answer it;
// a ticket in barAnswered has its question answered.
let barAsk = false;
// ORCH-5492: 'Let me type into the plain terminal' is on in the state the page reads (off is the default)
let barTyping = false;
let barAnswered = new Set();
// ORCH-1643: ORCH-238 and ORCH-214 suggest an answer with a reason (highlighted, the reason under the question);
// ORCH-201 suggests nothing (no answer highlighted)
const BAR_QUESTION = { id: 'q1', digest: 'd-q1', text: 'Keep the old file name when the same file is added twice?',
  options: ['Keep the old name', 'Add a number'], recommended: 'Keep the old name', because: 'links people already shared keep working.', answer: null };
// ORCH-1616 (owner's look stop: every pane asked the same question): each waiting ticket asks its own
const BAR_QUESTIONS = {
  'ORCH-238': BAR_QUESTION,
  'ORCH-201': { id: 'q1', digest: 'd-q1b', text: 'Send the weekly summary on Friday at 16:00 or Monday at 8:00?',
    options: ['Friday 16:00', 'Monday 8:00'], answer: null },
  'ORCH-214': { id: 'q1', digest: 'd-q1c', text: 'Show prices with VAT or without VAT in the shop?',
    options: ['With VAT', 'Without VAT', 'Both'], recommended: 'With VAT', because: 'most of the shop\'s customers are private people.', answer: null },
};
const barQuestion = key => BAR_QUESTIONS[key] || BAR_QUESTION;
async function liveBarState(page, tweak = null) {
  barPrefs = { pins: { t_bar228: true }, names: {} };
  barEnded = new Set();
  barAsk = false;
  barTyping = false;
  barAnswered = new Set();
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  const HELPER = { wait: 'you', run: 'working', idle: 'idle' };
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (!['session.pin', 'session.name'].includes(body.op)) return route.fallback();
    const id = body.args.session;
    if (body.op === 'session.pin') barPrefs.pins[id] = body.args.pinned;
    else if (body.args.name) barPrefs.names[id] = body.args.name; else delete barPrefs.names[id];
    route.fulfill({ json: barState });  // the server answers an action with the page's state
  });
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    const base = (st.tickets || []).find(t => t.id !== WIDGET_ID) || {};  // not the demo ticket of every widget kind
    const extra = BAR_SESSIONS.map(([s, key, title]) => ({ ...base, id: 't_bar' + key.slice(5), key, title,
      status: 'active', checks: [], sessions: [],
      questions: barAsk && s === 'wait' ? [{ ...barQuestion(key), answer: barAnswered.has('t_bar' + key.slice(5)) ? barQuestion(key).options[0] : null }] : [] }));
    st.tickets = [...(st.tickets || []).filter(t => !String(t.id).startsWith('t_bar')), ...extra];
    st.runs = { ...(st.runs || {}) };
    BAR_SESSIONS.forEach(([s, key]) => {
      if (barEnded.has('t_bar' + key.slice(5))) { delete st.runs['t_bar' + key.slice(5)]; return; }
      st.runs['t_bar' + key.slice(5)] = s === 'queue' ? { running: false, hold: 'Waits for a free place' }
        : { running: true, helper: { state: HELPER[s] }, claim: { agent: 'agent:claude' } };
    });
    // ORCH-4161: the core's one count goes with the runs it fakes (Focus's "N working", the menu and Monitor read it)
    if (st.counts && typeof st.counts === 'object') {
      const on = BAR_SESSIONS.filter(([s, key]) => s !== 'queue' && !barEnded.has('t_bar' + key.slice(5)));
      st.counts = { ...st.counts, working: on.filter(([s]) => s === 'run').length };
      if (st.counts.places && typeof st.counts.places === 'object') st.counts.places = { ...st.counts.places, held: on.length };
    }
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    st.settings = { ...(st.settings || {}), 
      addons: [...((st.settings || {}).addons || []).filter(a => a.name !== live.name), live] };
    if (barTyping) st.settings.terminal_typing_on = true;
    if (tweak) tweak(st);
    if (Array.isArray(st.tickets) && st.workspace) barState = st;  // a full state, not the poll's "unchanged"
    route.fulfill({ response: res, json: st });
  });
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { sessions: barSessions(), lines: 8, age_ms: 0 } }));
  // the stand-in tickets have no earlier sessions or files on the test server (it would answer 404)
  await page.route(/\/api\/(sessions|artifacts)\/t_bar\d+/, route => route.fulfill({ json: route.request().url().includes('/artifacts/') ? { files: [] } : { available: true, sessions: [] } }));
}
// The same 24 sessions as the live sessions API gives them (the shape in workspace-addons/dashboard/.../sessions.py).
const BAR_STATUS = { wait: 'needs-you', run: 'working', queue: 'in-line', idle: 'idle', ended: 'closed' };
const BAR_WORD = { wait: 'Needs you', run: 'Working', queue: 'In line', idle: 'Idle', ended: 'No session' };
function barSessions() {
  return BAR_SESSIONS.map(([s0, key, title], i) => {
    const s = barEnded.has('t_bar' + key.slice(5)) ? 'ended' : s0;
    const live = s !== 'queue' && s !== 'ended';
    return { id: 't_bar' + key.slice(5), key, title, status: BAR_STATUS[s], word: BAR_WORD[s],
      detail: s === 'run' ? 'Running the tests' : '', waiting_on: [],
      question: s === 'wait' ? barQuestion(key).text : null,
      lines: live ? ['⏺ Bash(node --test tests/attach.test.js)', '  ⎿ ✔ adds a picture to a ticket (38 ms)',
        '  ⎿ ✔ adds a note below the files (12 ms)', '⏺ ' + title + ': step ' + (2 + (i % 3)) + ' of 5'] : [],
      tool: live ? 'Claude Code' : null, model: i % 2 ? 'Opus' : 'Sonnet', mode: live ? 'live' : null,
      opened_at: null, open_seconds: live ? (20 + 3 * i) * 60 : null, idle_seconds: s === 'idle' ? 18 * 60 : null,
      closes_in_seconds: s === 'idle' ? 42 * 60 : live ? 3600 : null, last_at: null, kind: '',
      pinned: barPrefs.pins['t_bar' + key.slice(5)] === true, name: barPrefs.names['t_bar' + key.slice(5)] || null };
  });
}
// Step 16: every pane says what its session does, its last lines; the status popover has model, how long it is open and how long it
// stays, from the live sessions API, and keeps it current without a repaint (the keyboard place stays).
async function paneData(page, dash) {
  await liveBarState(page);
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.waitForSelector('#live-bar :is([data-lbar-open="t_bar238"], [data-lbar-list="helpers"])', { timeout: 10000 });
  if (!(await page.$('#live-bar [data-lbar-open="t_bar238"]'))) await page.click('#live-bar [data-lbar-list="helpers"]');  // its row is in the Helpers menu (ORCH-2198)
  await page.click('#live-bar [data-lbar-open="t_bar238"]');
  const body = '#live-dock .live-pane[data-session="t_bar238"] [data-live-body]';
  await page.waitForFunction(b => /Keep the old file name/.test(document.querySelector(b)?.textContent || ''), body, { timeout: 10000 });
  const lines = await page.$eval(body, el => el.querySelector('[data-live-lines]').textContent);
  if (!/step \d of 5/.test(lines)) throw new Error('the pane does not show the last lines: ' + lines);
  // the model, open time and how long it stays are in the status popover now (the pane body has no meta line)
  const pn = '#live-dock .live-pane[data-session="t_bar238"]';
  if (await page.$(body + ' [data-live-meta]')) throw new Error('the pane body still has a meta line');
  await page.click(pn + ' [data-key="live-status"]');
  await page.waitForSelector('[data-key="live-status-menu"]', { timeout: 3000 });
  const stat = await page.$eval('[data-key="live-status-menu"]', el => el.textContent.replace(/\s+/g, ' '));
  if (!/Sonnet/.test(stat) || !/\d+ min/.test(stat) || !/Stays open while it waits for you/.test(stat)) throw new Error('the status popover reads: ' + stat);
  const link = '[data-key="live-status-menu"] [data-key="live-open-ticket"]';
  await page.focus(link);
  await page.evaluate(() => window.LiveSessions.refresh());
  await page.waitForTimeout(300);
  if (!(await page.evaluate(l => document.activeElement === document.querySelector(l), link))) throw new Error('a new answer moved the keyboard place');
  // ORCH-679, since ORCH-817: the pane of a ticket's helper has Stop (ends the current step: run.interrupt) and End
  // session (asks once, then the ticket page's run.stop); both caught before orch. In the header of a wide or compact
  // pane, in More on a phone.
  const acts = [];
  await page.route('**/api/act', async route => {
    const b = route.request().postDataJSON();
    if (!['run.interrupt', 'run.stop'].includes(b.op)) return route.fallback();
    acts.push([b.op, b.args.ticket]);
    route.fulfill({ json: barState });
  });
  const pane = '#live-dock .live-pane[data-session="t_bar238"]';
  const inMore = !(await page.$(`${pane} [data-key="live-stop"]`));
  const stop = `${pane} [data-key="${inMore ? 'live-more-stop' : 'live-stop'}"]`;
  if (inMore) await page.click(`${pane} [data-key="live-pane-more"]`);
  const word = (await page.textContent(stop, { timeout: 5000 }).catch(() => '')).trim();
  // in More, Stop carries its line next to it (ORCH-1362): "Stop" + what it does
  if (!/^Stop(Ends the current step|$)/.test(word)) throw new Error(`the pane of a helper that waits has no Stop (it says "${word}")`);
  await page.click(stop);
  for (let i = 0; i < 20 && !acts.length; i++) await page.waitForTimeout(100);
  if (acts.length !== 1 || acts[0].join() !== 'run.interrupt,t_bar238') throw new Error('Stop did not ask orch to stop the current step: ' + JSON.stringify(acts));
  if (inMore && !(await page.$(`${pane} [data-key="live-more-end"]`))) await page.click(`${pane} [data-key="live-pane-more"]`);
  await page.click(`${pane} [data-key="${inMore ? 'live-more-end' : 'live-end'}"]`);
  await page.click(`${pane} [data-key="live-end-yes"]`, { timeout: 5000 });
  for (let i = 0; i < 20 && acts.length < 2; i++) await page.waitForTimeout(100);
  if (acts.length !== 2 || acts[1].join() !== 'run.stop,t_bar238') throw new Error('End session did not ask orch to stop that helper: ' + JSON.stringify(acts));
  await page.unroute('**/api/act');
  await page.evaluate(() => window.LiveLayer.open('t_bar238'));
  await noSideways(page);
}

// Step 17 (ORCH-687): a ticket's pane opens in Chat: its done step, what the helper said about it with the pull
// request inside, an earlier question with your answer, and the waiting question as an orange card above. Answering
// it there sends the answer (the stand-in server marks it answered, as orch does) and it moves into the chat as yours;
// a message from the box shows at once. Terminal shows the helper's screen; the choice stays after a reload.
// ORCH-1360: Tab from the top of the page never stops on something the Focus layer covers (the page scrolls it clear,
// a full-screen layer makes the page inert), and a chat that is longer than its pane scrolls with the keyboard.
async function noTabUnderLayer(page, stops = 40) {
  await page.evaluate(() => { document.activeElement?.blur?.(); window.scrollTo(0, 0); });
  await page.mouse.click(1, 1).catch(() => {});
  for (let i = 0; i < stops; i++) {
    await page.keyboard.press('Tab');
    const hit = await page.evaluate(() => {
      const el = document.activeElement, dock = document.getElementById('live-dock');
      if (!el || el === document.body || !dock || dock.contains(el)) return '';
      const r = el.getBoundingClientRect();
      if (!r.width || !r.height) return '';
      const top = document.elementFromPoint(Math.min(Math.max(r.left + r.width / 2, 0), innerWidth - 1), Math.min(Math.max(r.top + r.height / 2, 0), innerHeight - 1));
      return top && dock.contains(top) ? (el.getAttribute('aria-label') || el.textContent || el.tagName).trim().replace(/\s+/g, ' ').slice(0, 60) : '';
    });
    if (hit) throw new Error(`Tab stop ${i + 1} is under the Focus layer: ${hit}`);
  }
}
// ORCH-2680: a redraw of the pane (a state poll, a status change, the resize before) puts a new chat box there, and a
// new box starts at its newest message. Scrolled to the top just before such a redraw, the chat was back at its end
// when the check read it, and End could not move it (about every second run). So the check scrolls up until the chat
// on the page stays at its top, marks that box, and tries again when a redraw replaced the marked box during the keys.
// A chat that keeps jumping back to its end, or that the keys do not move while it stays the same box, still fails.
async function chatScrollsByKeyboard(page, chat) {
  for (let round = 1; ; round++) {
    const scroller = await page.evaluate(async c => {
      const find = () => {
        const log = document.querySelector(c);
        if (!log || log.tabIndex < 0) return [null, 'unfocusable'];
        for (let el = log; el && !el.matches('.live-pane'); el = el.parentElement) if (el.scrollHeight > el.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(el).overflowY)) return [el, 'yes'];
        return [null, 'short'];
      };
      const settle = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 250))));
      for (const end = Date.now() + 5000; Date.now() < end;) {
        const [el, how] = find();
        if (how !== 'yes') return how;
        el.scrollTop = 0;
        await settle();
        if (find()[0] === el && el.scrollTop === 0) { el.dataset.kbCheck = '1'; return 'yes'; }
      }
      return 'pinned';
    }, chat);
    if (scroller === 'unfocusable') throw new Error('the chat log cannot be reached by keyboard');
    if (scroller === 'short') return;  // nothing to scroll in this pane size
    if (scroller === 'pinned') throw new Error('the chat keeps going back to its end after it was scrolled to its top');
    await page.focus(chat);
    const before = await page.evaluate(c => { let n = 0; for (let el = document.querySelector(c); el && !el.matches('.live-pane'); el = el.parentElement) n += el.scrollTop; return n; }, chat);
    await page.keyboard.press('End');
    await page.keyboard.press('PageDown');
    await page.waitForTimeout(500);  // keyboard scrolling is animated
    // ORCH-3379: headless Chromium sometimes drops the scroll of the first keys after focus() (the keydown reaches the
    // chat, not prevented, and no scroll follows; locally 1 run in 3 at 390). A second End then scrolls: press it once
    // more before the check fails.
    const moved = await page.evaluate(([c, b]) => { let n = 0; for (let el = document.querySelector(c); el && !el.matches('.live-pane'); el = el.parentElement) n += el.scrollTop; return n > b; }, [chat, before]);
    if (!moved) { await page.keyboard.press('End'); await page.waitForTimeout(500); }
    const [after, same] = await page.evaluate(c => {
      let n = 0, same = false;
      for (let el = document.querySelector(c); el && !el.matches('.live-pane'); el = el.parentElement) { n += el.scrollTop; same = same || el.dataset.kbCheck === '1'; }
      return [n, same];
    }, chat);
    if (after > before) return;
    if (!same && round < 3) continue;  // a redraw put a new chat box there during the keys: once more on the new one
    const why = await page.evaluate(c => { const a = document.activeElement; const out = ['focus ' + (a?.className || a?.tagName)];
      for (let el = document.querySelector(c); el && !el.matches('.live-pane'); el = el.parentElement) out.push(`${el.className} ${el.scrollTop}/${el.scrollHeight}/${el.clientHeight} ${getComputedStyle(el).overflowY}`);
      return out.join(' | '); }, chat);
    throw new Error(`the chat does not scroll with End / Page Down (${before} -> ${after}${same ? '' : ', the chat box was drawn anew ' + round + ' times'}; ${why})`);
  }
}
// ORCH-2496: "Open terminal" sits in the label that stays at the top of the chat. A result card scrolled under it
// must not take its click: the card's own cover button was drawn over the label, so the click opened the result (and
// axe saw a target too small, only at the scroll positions where a card was there). Checked in a short window, where
// the chat scrolls, at the position where the card lies under the button.
// ORCH-3379: the page draws its panes again one frame after the resize: wait for it first. At 390 x 600 the pane body
// then scrolls to the waiting question and the message box, so the chat lies outside the body's view and the point of
// Open terminal shows the results shelf above it (develop CI 47839027542 failed on that shelf card). So the chat is
// scrolled into view first, and only a card of the chat itself on top of the button is the fault.
const nextPaint = page => page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 50)))));
async function openTerminalStaysOnTop(page, chat) {
  const size = page.viewportSize();
  await page.setViewportSize({ width: size.width, height: 600 });
  try {
    await nextPaint(page);
    const hit = await page.evaluate(c => {
      const box = document.querySelector(c), btn = box.querySelector('[data-key="live-chat-open-term"]'), card = box.querySelector('.result .result-open');
      if (!btn || !card) return 'no Open terminal or no result card in the chat';
      box.scrollIntoView({ block: 'nearest' });  // the pane body scrolls too: bring the chat itself into view first
      const at = () => { const r = btn.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };
      const under = () => { const [x, y] = at(), r = card.getBoundingClientRect(); return x > r.left && x < r.right && y > r.top && y < r.bottom; };
      for (box.scrollTop = 0; !under() && box.scrollTop < box.scrollHeight - box.clientHeight; box.scrollTop += 4);
      if (!under()) return '';  // the card never reaches the button here (it sits beside it): nothing to cover
      const top = document.elementFromPoint(...at());
      // (on a phone sheet the message box may lie over this part of the chat: only a card on top is the fault)
      box.scrollTop = box.scrollHeight;
      return top && top.closest('.result') && box.contains(top) ? 'a result card scrolled under Open terminal takes its click' : '';
    }, chat);
    if (hit) throw new Error(hit);
  } finally {
    await page.setViewportSize(size);
    // the page draws its panes again on the resize (one frame later): wait for it, so the next check does not race
    // the new chat box (ORCH-2661: with the label in at once, the keyboard check ran into that redraw)
    await nextPaint(page);
  }
}

async function chatView(page, dash) {
  await fakeTermStream(page);  // Terminal below shows the screen (ORCH-744)
  let answered = '';
  const sent = [];
  const tweak = st => {
    const t = (st.tickets || []).find(x => x.id === 't_bar238');
    if (!t) return;
    t.checklist = [
      { id: 'c1', text: 'Files can be dropped on a ticket', done: true, evidence: [
        { type: 'note', ref: 'node --test tests/attach.test.js', summary: 'Uploading works for pictures, pages and tables. Notes sit below the files.', by: 'agent:claude', at: '2026-11-19T14:21:00Z' },
        { type: 'pr', ref: 'https://github.com/severinlindenmann/orch/pull/1309', by: 'agent:claude', at: '2026-11-19T14:21:00Z' }] },
      { id: 'c2', text: 'Keep or change the file name', done: false, evidence: [] }];
    t.history = [{ at: '2026-11-19T14:02:00Z', by: 'agent:factory', via: 'cli', text: 'Claude started', chat_message: false }];
    t.questions = [
      { id: 'q1', text: 'Should notes sit above or below the files?', options: ['Below', 'Above'], answer: 'Below', answered_by: 'human:demo', asked_at: '2026-11-19T14:30:00Z', answered_at: '2026-11-19T14:33:00Z' },
      { id: 'q2', digest: 'd2', text: 'Keep the old file name when the same file is added twice?', options: ['Keep the old name', 'Use the new name'],
        recommended: 'Keep the old name', because: 'links people already shared keep working.',
        answer: answered || null, answered_by: answered ? 'human:demo' : undefined, asked_at: '2026-11-19T14:52:00Z', answered_at: answered ? new Date().toISOString() : undefined }];
  };
  await liveBarState(page, tweak);
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op === 'answer' && body.args.ticket === 't_bar238' && body.args.question === 'q2') answered = body.args.answer;
    else if (body.op === 'run.send' && body.args.ticket === 't_bar238') sent.push(body.args.text);
    else return route.fallback();
    const st = JSON.parse(JSON.stringify(barState));
    tweak(st);
    if (body.op === 'run.send') st.send_result = { id: 'p_17', delivered: 1, state: 'idle' };  // as the server answers
    route.fulfill({ json: st });
  });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.evaluate(() => { try { localStorage.removeItem('orch.live.view'); } catch {} });
  await page.waitForSelector('#live-bar :is([data-lbar-open="t_bar238"], [data-lbar-list="helpers"])', { timeout: 10000 });
  if (!(await page.$('#live-bar [data-lbar-open="t_bar238"]'))) await page.click('#live-bar [data-lbar-list="helpers"]');  // its row is in the Helpers menu (ORCH-2198)
  await page.click('#live-bar [data-lbar-open="t_bar238"]');
  const pane = '#live-dock .live-pane[data-session="t_bar238"]', chat = `${pane} [data-live-chat]`;
  await page.waitForFunction(c => /Step 1 done/.test(document.querySelector(c)?.textContent || ''), chat, { timeout: 10000 });
  const readRows = () => page.$$eval(`${chat} > *`, els => els.map(el => (el.dataset.w || 'e') + ' ' + el.textContent.replace(/\s+/g, ' ').trim())).catch(() => []);
  // ORCH-2204: the stand-in has no conversation orch can read, so the chat is the ticket's summary and says so on top
  const want = [/^e Summary from the ticket\s*Open terminal$/, /^e 19 Nov 2026$/,  // a day line when the chat began before today (ORCH-4701)
    /^e ✓ The helper started/, /^e ✓ Step 1 done: Files can be dropped on a ticket/, /^h Helper · .*Uploading works/,
    // ORCH-3274: an answered question shrinks to one line in the chat (who answered, the answer, the time, the question)
    /^e ✓ (Demo|You) answered: Below · .*above or below the files\?$/];
  // ORCH-2396: the chat draws itself again when the state arrives; read once right then it was empty (CI 46079433360,
  // "the chat reads:" with nothing after it). So read until the rows are the wanted ones, at most 10 s.
  const asWanted = rows => rows.length === want.length && want.every((re, i) => re.test(rows[i]));
  let rows = await readRows();
  for (const end = Date.now() + 10000; !asWanted(rows) && Date.now() < end;) { await page.waitForTimeout(100); rows = await readRows(); }
  if (!asWanted(rows)) throw new Error('the chat reads: ' + rows.join(' || '));
  if (await page.isVisible(`${pane} [data-live-lines]`)) throw new Error('Chat also shows the last lines');
  await openTerminalStaysOnTop(page, chat);
  // ORCH-697: the step's pull request is a result widget inside its message; a click opens it big
  const prw = `${chat} .live-chat-msg .result[data-type="pr"]`;
  await page.waitForSelector(prw, { timeout: 10000 });
  if (!/Pull request 1309/.test(await page.textContent(prw))) throw new Error('the pull request widget does not name pull request 1309');
  const ask = `${pane} [data-live-ask]`;
  if (!/Keep the old file name/.test(await page.textContent(ask))) throw new Error('the waiting question is not shown above the chat');
  if (rows.some(r => /Keep the old file name/.test(r))) throw new Error('the waiting question is also a chat message');
  const [edge, goal] = await page.evaluate(a => {
    const t = document.createElement('span'); t.style.color = 'var(--needs-you)'; document.body.append(t);
    const g = getComputedStyle(t).color; t.remove();
    // ORCH-3274: open asks are a stack of cards without a frame around it; each card has the orange edge
    const card = document.querySelector(a + ' > .live-pin') || document.querySelector(a);
    return [getComputedStyle(card).borderTopColor, g];
  }, ask);
  if (edge !== goal) throw new Error(`the question card is not orange (${edge}, want ${goal})`);
  await noSideways(page);
  await chatScrollsByKeyboard(page, chat);
  await noTabUnderLayer(page);
  // answer inside the chat
  await page.click(`${ask} [data-key="live-ask-option-0"]`);
  // ORCH-1359: the toast offers Undo; the answer is sent when its Undo window (about 5 s) ends
  await page.waitForSelector('#ui-toasts .ui-toast button:text-is("Undo")', { timeout: 5000 }).catch(() => { throw new Error('the answer toast offers no Undo'); });
  await page.waitForFunction(([c, a]) => /Keep the old name/.test(document.querySelector(c)?.textContent || '') && document.querySelector(a)?.hidden, [chat, ask], { timeout: 15000 });
  if (answered !== 'Keep the old name') throw new Error('the answer sent was ' + JSON.stringify(answered));
  // a message from the box shows as yours at once
  await page.fill(`${pane} [data-live-msg-text]`, 'Please also try a PDF.');
  await page.click(`${pane} [data-key="live-msg-send"]`);
  await page.waitForFunction(c => /You · [^]*Please also try a PDF\./.test(document.querySelector(c)?.textContent || ''), chat, { timeout: 10000 });
  for (const end = Date.now() + 8000; !sent.length && Date.now() < end;) await page.waitForTimeout(100);  // ORCH-3929: shown before it is sent
  if (sent.join() !== 'Please also try a PDF.') throw new Error('the message sent was ' + JSON.stringify(sent));
  // Terminal: the helper's screen; the choice stays after a reload; back to Chat
  const pick = async v => {
    if (await page.isVisible(`${pane} [data-key="live-view-${v}"]`)) return page.click(`${pane} [data-key="live-view-${v}"]`);
    await page.click(`${pane} [data-key="live-pane-more"]`);  // a narrow pane: the choice is in More
    await page.click(`${pane} [data-key="live-more-view"]`);
  };
  await pick('term');
  await page.waitForFunction(p => document.querySelector(p + ' [data-live-body]')?.dataset.liveView === 'term', pane, { timeout: 5000 });
  await page.waitForSelector(`${pane} .term`, { timeout: 5000 });  // the real screen (ORCH-744) where the last lines were
  if (await page.isVisible(chat)) throw new Error('Terminal does not show the screen instead of the chat');
  await page.reload();
  await mainHasText(page);
  await page.waitForFunction(p => document.querySelector(p + ' [data-live-body]')?.dataset.liveView === 'term', pane, { timeout: 10000 });
  await pick('chat');
  await page.waitForFunction(c => { const el = document.querySelector(c); return el && !el.hidden && /Step 1 done/.test(el.textContent); }, chat, { timeout: 5000 });
  answered = '';  // the picture: the chat with the waiting question above it
  await page.evaluate(() => window.LiveSessions.refresh());
  await page.reload();
  await mainHasText(page);
  await page.waitForFunction(a => { const el = document.querySelector(a); return el && !el.hidden; }, ask, { timeout: 10000 });
  await newestWhole(page, 'with a waiting question');
  await layerTextScale(page, 'chat');
  await noSideways(page);
}

// Steps 20 and 21 (ORCH-697): the result widgets. The demo ticket (widgets_ticket.json) has one result of every kind:
// e2e/focus_insights/dashboard_server.py writes its files into the test workspace and the real server reads them; the
// ticket joins the page's state here and the list of its result files comes from a stand-in, as orch lists them.
const WIDGET_DEMO = require('./widgets_ticket.json');
const WIDGET_ID = WIDGET_DEMO.ticket.id;
const WIDGET_KINDS = ['md', 'text', 'code', 'data', 'table', 'page', 'pdf', 'picture', 'video', 'audio', 'chart', 'change', 'pr', 'archive', 'link', 'file'];
function widgetFiles() {
  const fs = require('node:fs'), path = require('node:path');
  const samples = path.join(__dirname, '..', '..', 'workspace', 'src', 'orch_ui', 'static', 'samples');
  // made in the order listed, the picture last: the tile shows it as the newest result
  return Object.entries(WIDGET_DEMO.files).map(([name, f], i) => ({ name, mtime: name === 'home-390.svg' ? '2026-11-19T14:40:00Z' : `2026-11-19T13:${String(30 + i).padStart(2, '0')}:00Z`,
    size: f.sample ? fs.statSync(path.join(samples, f.sample)).size : Buffer.byteLength(f.text) }));
}
// The overlay: open from a widget, step through with the arrow keys, Esc closes and the keyboard is back on the opener.
async function overlayRound(page, opener, want, keys = false) {
  await scrollTo(page, opener, true);
  // keys: open it from the keyboard (a phone sheet with the Results strip leaves the chat a few lines; the message box
  // stays over the lower part of a widget there, so a click in its middle would land on the box)
  if (keys) { await page.locator(opener).first().focus(); await page.keyboard.press('Enter'); } else await page.locator(opener).first().click();
  const dlg = 'dialog.result-overlay[open]';
  await page.waitForSelector(dlg, { timeout: 5000 });
  const titles = [await page.textContent(`${dlg} .result-ov-title`)];
  const pos = await page.textContent(`${dlg} .result-ov-pos`);
  const total = Number((/of (\d+)/.exec(pos) || [])[1] || 1);
  if (want && total < want) throw new Error(`the overlay steps through ${total} results, want ${want}`);
  for (let i = 1; i < total; i++) {
    await page.keyboard.press('ArrowRight');
    titles.push(await page.textContent(`${dlg} .result-ov-title`));
  }
  if (new Set(titles).size !== total) throw new Error('the arrows do not reach every result: ' + titles.join(', '));
  await page.keyboard.press('Escape');
  await page.waitForFunction(d => !document.querySelector(d), dlg, { timeout: 5000 });
  const back = await page.evaluate(o => { const el = document.querySelector(o); return !!el && document.activeElement === el; }, opener);
  if (!back) throw new Error('after Esc the keyboard is not back on the widget that opened the overlay');
  return titles;
}
// Step 20: the 16 widgets in the style guide, small, each opens big, the arrows go through, Esc closes; the states.
async function widgetsGuide(page, dash) {
  await page.goto(dash + '/styleguide/#result-widgets');
  await page.waitForSelector('#rw-grid [data-type]', { timeout: 15000 });
  const kinds = await page.$$eval('#rw-grid [data-type]', els => els.map(el => el.dataset.type));
  const miss = WIDGET_KINDS.filter(k => !kinds.includes(k));
  if (kinds.length !== 16 || miss.length) throw new Error(`the style guide shows ${kinds.length} widgets; missing: ${miss.join(', ')}`);
  await overlayRound(page, '#rw-grid .result[data-type="md"] .result-open', 15);
  for (const st of ['empty', 'loading', 'error', 'large']) if (!(await page.$(`#rw-states .result[data-state="${st}"]`))) throw new Error(`no ${st} state in the style guide`);
  await scrollTo(page, '#rw-grid');
  await noSideways(page);
  // ORCH-1616 (owner's look stop): the picture shows the widgets inside the app, as results in a session's pane
  await widgetsInPane(page, dash);
}
// The demo ticket of every widget kind as a live session; its pane shows its results in the Results column (a strip
// above the chat on a phone), full screen so they show at their size.
async function widgetDemoState(page) {
  await liveBarState(page, st => {
    st.tickets = [...(st.tickets || []).filter(t => t.id !== WIDGET_ID), JSON.parse(JSON.stringify(WIDGET_DEMO.ticket))];
    st.runs = { ...(st.runs || {}), [WIDGET_ID]: { running: true, helper: { state: 'working' }, claim: { agent: 'agent:claude' } } };
  });
  const files = widgetFiles();
  await page.route(`**/api/artifacts/${WIDGET_ID}`, route => route.fulfill({ json: { available: true, files } }));
  const demo = { id: WIDGET_ID, key: WIDGET_DEMO.ticket.key, title: WIDGET_DEMO.ticket.title, status: 'working', word: 'Working',
    detail: 'Checking the previews', waiting_on: [], question: null, lines: ['⏺ Bash(node --test tests/attach.test.js)', '  ⎿ ✔ a table shows its rows (7 ms)'],
    tool: 'Claude Code', model: 'Opus', mode: 'live', opened_at: null, open_seconds: 34 * 60, idle_seconds: null, closes_in_seconds: 3600,
    last_at: null, kind: '', pinned: true, name: null };
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { sessions: [demo, ...barSessions()], lines: 8, age_ms: 0 } }));
}
async function widgetsInPane(page, dash) {
  await widgetDemoState(page);
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.evaluate(id => window.LiveLayer.open(id), WIDGET_ID);
  const pane = `#live-dock .live-pane[data-session="${WIDGET_ID}"]`;
  await page.waitForSelector(`${pane} [data-key="live-pane-more"]`, { timeout: 15000 });
  if (!(await page.$('#live-dock[data-mode="full"]'))) await fullScreen(page, pane);
  await page.waitForFunction(p => document.querySelectorAll(p + ' .live-shelf .result[data-type]').length >= 6, pane, { timeout: 15000 })
    .catch(async () => { throw new Error('the pane shows no results: ' + await page.textContent(pane)); });
}
// Step 21: the demo ticket's results on its wall tile (the newest, small, "+N more"), inside its session's chat (each
// step's results in that step's message) and on its ticket page (all 16 kinds); a click opens the same overlay.
// Extra pictures of a step's middle states for the Look stop, only when FD_EXTRA names a folder (not part of the run).
// ORCH-1356: the Results shelf of a ticket's pane, placed as draft D does: a column beside the chat in the bottom layer
// (from 900 px) and in full screen, a one-row strip above the chat on the right and on a phone; an empty line without results.
async function shelfView(page, dash, width) {
  await liveBarState(page, st => {
    const none = (st.tickets || []).find(x => x.id === 't_bar201');
    if (none) Object.assign(none, { checklist: [], refs: [], evidence: [] });
    const t = (st.tickets || []).find(x => x.id === 't_bar238');
    if (t) t.checklist = [{ id: 'c1', text: 'Files can be dropped on a ticket', done: true, evidence: [
      { type: 'pr', ref: 'https://github.com/severinlindenmann/orch/pull/1309', by: 'agent:claude', at: '2026-11-19T14:21:00Z' }] }];
  });
  await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  const open = async id => {
    await page.waitForSelector(`#live-bar :is([data-lbar-open="${id}"], [data-lbar-list])`, { timeout: 10000 });
    if (!(await page.isVisible(`#live-bar [data-lbar-open="${id}"]`))) await page.click('#live-bar [data-lbar-list="helpers"]');  // its row is in the Helpers menu (ORCH-2198)
    await page.click(`#live-bar [data-lbar-open="${id}"]`);
  };
  // a ticket with no results: the shelf says so in one line (as a column; the strip above the chat is then hidden, ORCH-2314)
  await open('t_bar201');
  const empty = '#live-dock .live-pane[data-session="t_bar201"] .live-shelf';
  await page.waitForFunction(sel => /Nothing yet\. Pictures, pages and tables show up here\./.test(document.querySelector(sel)?.textContent || ''), empty, { timeout: 10000 });
  await page.click('#live-dock .live-pane[data-session="t_bar201"] [data-key="live-close"]');
  await page.waitForSelector('#live-dock .live-pane[data-session="t_bar201"]', { state: 'detached', timeout: 5000 });
  // a ticket with a result: the widget sits on the shelf, outside the chat
  await open('t_bar238');
  const inPane = '.live-pane[data-session="t_bar238"]', pane = `#live-dock ${inPane}`, shelf = `${pane} .live-shelf`;
  await page.waitForSelector(`${shelf} .result[data-type="pr"]`, { timeout: 10000 });
  if ((await page.getAttribute(shelf, 'aria-label')) !== 'Results') throw new Error('the shelf is not called Results');
  if (!/Pull request 1309/.test(await page.textContent(`${shelf} .result[data-type="pr"]`))) throw new Error('the shelf does not show pull request 1309');
  const where = () => page.evaluate(p => {
    const sh = document.querySelector(p + ' .live-shelf').getBoundingClientRect(), pb = document.querySelector(p + ' .live-pbw > .live-pb').getBoundingClientRect();
    return sh.left >= pb.right - 1 ? 'beside' : sh.bottom <= pb.top + 1 ? 'above' : 'overlap';
  }, pane);
  const mode = async m => {
    await page.click('[data-key="live-place"]');
    await page.click(`[data-key="live-place-menu"] [data-mode="${m}"]`);
    await page.waitForSelector(`#live-dock[data-mode="${m}"] ${inPane} .live-shelf .result`, { timeout: 5000 });
  };
  if (width < 900) {  // a phone, and the bottom layer under 900 px: a strip above the chat
    if (await where() !== 'above') throw new Error('on a phone the shelf is not a strip above the chat');
    const h = await page.$eval(shelf, el => el.getBoundingClientRect().height);
    if (h > 160) throw new Error(`on a phone the strip takes ${Math.round(h)} px; it should be one row`);
    return;
  }
  if (!(await page.$('#live-dock[data-mode="bottom"]'))) await mode('bottom');
  if (await where() !== 'beside') throw new Error('in the bottom layer the shelf is not a column beside the chat');
  const w = await page.$eval(shelf, el => Math.round(el.getBoundingClientRect().width));
  if (Math.abs(w - 360) > 2) throw new Error(`the shelf in the bottom layer is ${w} px wide, draft D has 360`);
  await mode('right');
  if (await where() !== 'above') throw new Error('on the right the shelf is not a strip above the chat');
  await extraShot(page, 'fd-34-shelf-right', width);
  await fullScreen(page, pane);
  await page.waitForSelector(`#live-dock[data-mode="full"] ${inPane} .live-shelf .result`, { timeout: 5000 });
  if (await where() !== 'beside') throw new Error('in full screen the shelf is not a column beside the chat');
  const wf = await page.$eval(shelf, el => Math.round(el.getBoundingClientRect().width));
  if (Math.abs(wf - 320) > 2) throw new Error(`the shelf in full screen is ${wf} px wide, draft D has 320`);
  await extraShot(page, 'fd-34-shelf-full', width);
  await page.keyboard.press('Escape');
  await page.waitForSelector('#live-dock:not([data-mode="full"])', { timeout: 5000 });
  if (!(await page.$('#live-dock[data-mode="bottom"]'))) await mode('bottom');
  await page.waitForSelector(`${shelf} .result`, { timeout: 5000 });
}
// Minimise the layer to the bar when a pane is open (Bar only is in a pane's More under Where Focus sits, ORCH-2199); nothing open: nothing to do
async function minLayer(page) {
  const more = page.locator('#live-dock [data-key="live-pane-more"]:visible').first();
  if (!(await more.count())) return;
  await more.click().catch(() => {});
  await page.click('[data-key="live-more-menu"] [data-live="place"][data-mode="bar"]', { timeout: 3000 }).catch(() => page.keyboard.press('Escape'));
}
// Split right of a pane (ORCH-2200): Split right, then Chat with..., then the first live session not shown yet.
// Split right / down opens its menu: from the header, or from More when the pane is under 720 px (ORCH-2199 fold, ORCH-2314)
async function openSplit(page, btn) {
  if (await page.isVisible(btn)) { await page.click(btn); return; }
  await page.click(btn.replace(/\[data-key="live-split-(right|down)"\]$/, '[data-key="live-pane-more"]'));
  await page.click(btn.replace(/^.*\[data-key="live-split-(right|down)"\]$/, '[data-key="live-more-menu"] [data-key="live-more-split-$1"]'));
}
// Full screen of a pane (ORCH-2199, owner pick G a): the header's Full screen; a phone pane has none, so there it is
// "Where Focus sits", Full screen, in More (More has no Full screen item of its own any more).
async function fullScreen(page, pane) {
  const btn = `${pane} [data-key="live-full"]`;
  if (await page.isVisible(btn)) { await page.click(btn); return; }
  await page.click(`${pane} [data-key="live-pane-more"]`);
  await page.click('[data-key="live-more-menu"] [data-live="place"][data-mode="full"]');
}
async function splitBeside(page, btn) {
  await openSplit(page, btn);
  await page.click('[data-key="live-split-menu"] [data-key="live-split-chat"]');
  await page.waitForSelector('[data-key="live-split-menu"] [data-key="live-split-pick"]', { timeout: 5000 });
  await page.click('[data-key="live-split-menu"] [data-key="live-split-pick"]');
}
async function paneMin(page, pane) {
  await page.click(`${pane} [data-key="live-pane-more"]`);
  await page.click('[data-key="live-more-menu"] [data-live="place"][data-mode="bar"]').catch(() => page.keyboard.press('Escape'));
}
async function extraShot(page, name, width) {
  const dir = process.env.FD_EXTRA;
  if (!dir || !width) return;
  await page.waitForTimeout(300);
  await page.screenshot({ path: require('node:path').join(dir, `${name}-${width}.png`) });
}
async function widgetsTicket(page, dash, width) {
  await widgetDemoState(page);
  await page.addInitScript(() => { try { localStorage.removeItem('orch.live.wall'); localStorage.removeItem('orch.live.view'); Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  // 1. the wall tile: the newest result, small, and "+N more"
  await page.goto(dash + '/#addon/focus');
  const tile = tileOf(WIDGET_ID);
  await page.waitForSelector(`${tile} .wall-results .result`, { timeout: 15000 });
  const onTile = await page.$$eval(`${tile} .wall-results .result`, els => els.map(el => el.dataset.type));
  if (onTile.join() !== 'picture') throw new Error(`the tile shows ${onTile.join(', ') || 'nothing'}, want the newest result, the picture`);
  const more = (await page.textContent(`${tile} .result-more`)).trim();
  if (!/^\+\d+ more$/.test(more)) throw new Error('the tile does not say how many more results: ' + more);
  await overlayRound(page, `${tile} .wall-results .result-open`, 15);
  await scrollTo(page, tile);
  await extraShot(page, 'fd-21a-tile', width);
  // 2. the session's chat: each step's results inside its message
  await page.click(`${tile} [data-wall-open]`);
  const chat = `#live-dock .live-pane[data-session="${WIDGET_ID}"] [data-live-chat]`;
  await page.waitForFunction(c => document.querySelectorAll(c + ' .live-chat-msg .results-host [data-type]').length >= 7, chat, { timeout: 15000 });
  const inChat = await page.$$eval(`${chat} .live-chat-msg`, els => els.map(m => [...m.querySelectorAll('.results-host [data-type]')].map(r => r.dataset.type).sort().join(',')).filter(Boolean));
  if (inChat.join(' | ') !== 'md,pr,text | link,page,picture,video') throw new Error('the chat messages carry: ' + inChat.join(' | '));
  await overlayRound(page, `${chat} .live-chat-msg .result[data-type="picture"] .result-open`, 15, width <= 720);
  await extraShot(page, 'fd-21b-chat', width);
  // the layer goes to the bar, so the ticket page is seen whole (the session stays open in the bar)
  await paneMin(page, `#live-dock .live-pane[data-session="${WIDGET_ID}"]`);
  // 3. the ticket page (O-07, owner 28 Nov): the Overview lists the result files as rows, one per file, not as widgets
  await page.evaluate(id => { location.hash = '#ticket/' + id; }, WIDGET_ID);
  const rows = `[data-key="ticket-page-${WIDGET_ID}"] #ticket-panel-overview .file-row`;
  await page.waitForSelector(rows, { timeout: 15000 });
  if (await page.locator(`[data-key="ticket-results-${WIDGET_ID}"]`).count()) throw new Error('the ticket Overview still draws the result widgets');
  await page.locator(rows).first().scrollIntoViewIfNeeded();
  await noSideways(page);
}

// Step 19 (ORCH-696): voice into the message box. The relay is on in the page's state (the relay add-on on and
// connected, as Settings reads it); the sound goes to POST /api/voice/words, answered here as the dashboard does with
// the local relay stand-in (workspace/tests/fakes.py: "Please keep the old file name."). The fake microphone of the
// browser speaks. The real server with the stand-in itself: workspace-addons/dashboard/tests/test_voice.py.
async function voiceBox(page, dash) {
  let relayOn = true;
  const heard = [], sent = [];
  await liveBarState(page, st => {
    const relay = { name: 'relay', label: 'Relay', active: relayOn, detail: relayOn ? { connected: true, address: 'https://relay.example', workspaces: [] } : null };
    st.settings = { ...(st.settings || {}), addons: [...((st.settings || {}).addons || []).filter(a => a.name !== 'relay'), relay] };
  });
  await page.route('**/api/voice/words', async route => {
    const r = route.request(), kind = (r.headers()['content-type'] || '').split(';')[0];
    heard.push({ kind, size: (r.postDataBuffer() || Buffer.alloc(0)).length });
    if (!/^audio\/(webm|mp4|m4a|wav)$/.test(kind) || !heard[heard.length - 1].size) return route.fulfill({ status: 415, contentType: 'text/plain', body: 'no' });
    route.fulfill({ json: { text: 'Please keep the old file name.' } });
  });
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op === 'run.send') { sent.push(body.args.text); return route.fulfill({ json: barState }); }
    return route.fallback();
  });
  const pane = '#live-dock .live-pane[data-session="t_bar238"]', mic = `${pane} [data-key="live-voice"]`;
  const strip = `${pane} [data-key="live-voice-strip"]`, box = `${pane} [data-live-msg-text]`;
  const openPane = async () => {
    await page.goto('about:blank');  // the same #home address would not load the page again
    await page.goto(dash + '/#home');
    await mainHasText(page);
    await page.waitForSelector('#live-bar :is([data-lbar-open="t_bar238"], [data-lbar-list="helpers"])', { timeout: 10000 });
    if (!(await page.$(pane))) {
      if (!(await page.$('#live-bar [data-lbar-open="t_bar238"]'))) await page.click('#live-bar [data-lbar-list="helpers"]');  // its row is in the Helpers menu (ORCH-2198)
      await page.click('#live-bar [data-lbar-open="t_bar238"]');
    }
    await page.waitForSelector(box, { timeout: 10000 });
  };
  const speak = async () => {
    await page.click(mic);
    await page.waitForFunction(s => /Listening \d:\d\d/.test(document.querySelector(s)?.textContent || ''), strip, { timeout: 10000 });
    if (await page.isVisible(mic)) throw new Error('the microphone still shows while listening');
    await page.waitForTimeout(1300);
    await page.click(`${pane} [data-key="live-voice-stop"]`);
    await page.waitForFunction(b => /Please keep the old file name\./.test(document.querySelector(b)?.value || ''), box, { timeout: 10000 });
  };
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.evaluate(() => { try { localStorage.removeItem('orch.live.view'); } catch {} });
  await openPane();
  await page.waitForSelector(mic, { timeout: 10000 });
  // a blocked microphone: one plain sentence, nothing recorded
  await page.evaluate(() => {
    window.__gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('blocked', 'NotAllowedError'));
  });
  await page.click(mic);
  await page.waitForFunction(p => /^The microphone is blocked for this page; allow it in the browser, then try again\.$/.test(document.querySelector(p + ' [data-key="live-voice-error"]')?.textContent || ''), pane, { timeout: 10000 });
  await page.evaluate(() => { navigator.mediaDevices.getUserMedia = window.__gum; });
  // listening says so; Esc cancels only the voice (the panel stays open), nothing is turned into words
  await page.click(mic);
  await page.waitForFunction(s => /Listening \d:\d\d/.test(document.querySelector(s)?.textContent || ''), strip, { timeout: 10000 });
  await noSideways(page);
  if (process.env.FD_SHOTS) {  // a folder: a picture of the listening strip too, for the look review
    await page.$eval(`${pane} [data-key="live-msg"]`, f => f.scrollIntoView({ block: 'end' }));
    await page.waitForTimeout(1200);
    await page.screenshot({ path: `${process.env.FD_SHOTS}/fd-19-voice-listening-${page.viewportSize().width}.png` });
  }
  await page.keyboard.press('Escape');
  await page.waitForFunction(([s, m]) => !document.querySelector(s) && document.querySelector(m), [strip, mic], { timeout: 10000 });
  if (heard.length) throw new Error('a cancelled recording was turned into words');
  if (await page.$(`${pane} [data-key="live-voice-error"]`)) throw new Error('the old refusal is still shown after a new try');
  // closing the pane while listening stops the microphone; nothing is turned into words
  await page.evaluate(() => {
    const ask = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    window.__streams = [];
    navigator.mediaDevices.getUserMedia = async c => { const st = await ask(c); window.__streams.push(st); return st; };
  });
  await page.click(mic);
  await page.waitForFunction(s => /Listening \d:\d\d/.test(document.querySelector(s)?.textContent || ''), strip, { timeout: 10000 });
  await page.click(`${pane} [data-key="live-close"]`);
  await page.waitForFunction(() => window.__streams.length && window.__streams.every(st => st.getTracks().every(t => t.readyState === 'ended')), null, { timeout: 5000 })
    .catch(() => { throw new Error('the microphone keeps listening after its pane closed'); });
  if (heard.length) throw new Error('a recording of a closed pane was turned into words');
  await openPane();
  await page.waitForSelector(mic, { timeout: 10000 });
  // speak, stop: the words land in the box with the line under it, and nothing is sent
  await page.fill(box, 'Thanks.');
  await page.dispatchEvent(box, 'input');
  await speak();
  if (heard.length !== 1 || !/^audio\//.test(heard[0].kind) || !heard[0].size) throw new Error('the recording sent: ' + JSON.stringify(heard));
  if ((await page.inputValue(box)) !== 'Thanks. Please keep the old file name.') throw new Error('the box reads ' + JSON.stringify(await page.inputValue(box)));
  if (!/^From your voice\. Check the words, change what is wrong, then send\.$/.test(await page.textContent(`${pane} [data-key="live-voice-done"]`))) throw new Error('the line under the words is missing');
  await page.waitForTimeout(1500);
  if (sent.length) throw new Error('the words were sent by themselves: ' + JSON.stringify(sent));
  // change them: the line goes on the first key, the words stay
  await page.focus(box);
  await page.keyboard.press('End');
  await page.keyboard.type(' And add a note.');
  if (await page.$(`${pane} [data-key="live-voice-done"]`)) throw new Error('the line stays while changing the words');
  if (!/file name\. And add a note\.$/.test(await page.inputValue(box))) throw new Error('the change did not land: ' + await page.inputValue(box));
  if (sent.length) throw new Error('changing the words sent them');
  // the relay off: no microphone, no hint to turn it on
  relayOn = false;
  await openPane();
  await page.waitForTimeout(500);
  if (await page.$(mic)) throw new Error('the microphone shows with the relay off');
  if (/relay|microphone|speak/i.test(await page.textContent(`${pane} [data-key="live-msg"]`))) throw new Error('the box hints at the relay while it is off');
  // on again, for the picture: the words in the box, ready to check
  relayOn = true;
  await page.fill(box, '');
  await page.dispatchEvent(box, 'input');
  await openPane();
  await page.waitForSelector(mic, { timeout: 10000 });
  await speak();
  if (await page.$eval(box, b => b.scrollHeight > b.clientHeight + 1)) throw new Error('the words do not fit in the box to check them');
  await noSideways(page);
  await page.$eval(`${pane} [data-key="live-msg"]`, f => f.scrollIntoView({ block: 'end' }));  // the picture: the box with the words, ready to check
}
// Step 18 (ORCH-695): the message box of a ticket's pane takes files by the clip, a pasted screenshot and a file dropped
// on the pane; each shows as a preview (a picture's thumbnail or a file chip) that can be taken out before Send. Send
// puts the files on the ticket (ticket.attach) and then tells the helper (run.send), the ticket page's one way. The sent
// message carries the files as small previews and stays after a reload (orch lists it in run status sent_input).
const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==';
// ORCH-1616: a real screenshot of a page (the docs' phone picture), so a preview shows a picture, not a green square
const SHOT = require('node:fs').readFileSync(require('node:path').join(__dirname, '../../docs/images/dashboard-mobile-mode.png')).toString('base64');
/** ORCH-1359: a toast never covers the Focus bar or a layer's message box (draft D). Returns a problem or ''. */
async function toastCovers(page) {
  return page.evaluate(() => {
    const seen = el => { const r = el.getBoundingClientRect(); return r.width && r.height && getComputedStyle(el).visibility !== 'hidden' ? r : null; };
    const meet = (a, b) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
    for (const t of document.querySelectorAll('#ui-toasts .ui-toast')) {
      const tr = seen(t); if (!tr) continue;
      for (const el of document.querySelectorAll('#live-bar, .live-bar, .live-msg')) {
        const r = seen(el);
        if (r && meet(tr, r)) return `a toast ("${t.textContent.slice(0, 60)}") covers ${el.matches('.live-msg') ? 'the message box' : 'the Focus bar'}`;
      }
    }
    return '';
  });
}

async function messageBox(page, dash) {
  const attached = [], sent = [];
  const tweak = st => {
    const t = (st.tickets || []).find(x => x.id === 't_bar238');
    if (!t) return;
    // ORCH-1616: the single pane shows the same question card as a split pane: the choices plus Write an answer
    t.questions = [{ ...BAR_QUESTION }];
    t.checklist = [{ id: 'c1', text: 'Files can be dropped on a ticket', done: false, evidence: [] }];
    t.history = [{ at: new Date(Date.now() - 30 * 60e3).toISOString(), by: 'agent:factory', via: 'cli', text: 'Claude started', chat_message: false }];
    // relay voice on, as in draft D: the microphone shows beside Send (ORCH-1568; without relay it is hidden, R1.1)
    const relay = { name: 'relay', label: 'Relay', active: true, detail: { connected: true, address: 'https://relay.example', workspaces: [] } };
    st.settings = { ...(st.settings || {}), addons: [...((st.settings || {}).addons || []).filter(a => a.name !== 'relay'), relay] };
    const run = st.runs?.t_bar238;
    if (run) run.sent_input = sent.map((text, i) => ({ id: 'p_18' + i, text, at: new Date(Date.now() - 60e3).toISOString(), by: st.me || 'human:demo', read: true }));
  };
  await liveBarState(page, tweak);
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.args?.ticket !== 't_bar238' || !['ticket.attach', 'run.send'].includes(body.op)) return route.fallback();
    const st = JSON.parse(JSON.stringify(barState));
    if (body.op === 'ticket.attach') { attached.push(...body.args.files.map(f => f.name)); st.attached = { saved: body.args.files.map(f => f.name), failed: [] }; }
    else { sent.push(body.args.text); st.send_result = { id: 'p_18', delivered: 1, state: 'idle' }; }
    tweak(st);
    route.fulfill({ json: st });
  });
  await page.route(/\/api\/file\?/, route => /\.png(&|$)/.test(route.request().url())
    ? route.fulfill({ contentType: 'image/png', body: Buffer.from(SHOT, 'base64') }) : route.fulfill({ contentType: 'text/plain', body: 'second file\n' }));
  // the files sent from the box are on the ticket: its Results list them (ORCH-1616)
  await page.route(/\/api\/artifacts\/t_bar238/, route => route.fulfill({ json: { files: attached.map(n => ({ name: n, size: /\.png$/.test(n) ? 52163 : 12, mtime: new Date().toISOString() })) } }));
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.waitForSelector('#live-bar :is([data-lbar-open="t_bar238"], [data-lbar-list="helpers"])', { timeout: 10000 });
  if (!(await page.$('#live-bar [data-lbar-open="t_bar238"]'))) await page.click('#live-bar [data-lbar-list="helpers"]');  // its row is in the Helpers menu (ORCH-2198)
  await page.click('#live-bar [data-lbar-open="t_bar238"]');
  const pane = '#live-dock .live-pane[data-session="t_bar238"]', box = `${pane} [data-key="live-msg-box"]`, tiles = `${box} .attachment-tile`;
  const chat = `${pane} [data-live-chat]`;
  await page.waitForSelector(`${box} [data-live-msg-text]`, { timeout: 10000 });
  const hint = await page.textContent(box);
  if (!/up to 10 files, 25 MB each/.test(hint)) throw new Error('the box does not say its limits in plain words: ' + hint);
  // ORCH-1616: the limits show only while dragging or after an error, not all the time
  if (await page.isVisible(`${box} .composer-hint`)) throw new Error('the limits hint shows while nothing is dragged');
  // ORCH-1616: one question card everywhere: the single pane shows the choices, never a lone Answer on the ticket
  await page.waitForSelector(`${pane} [data-key="live-ask-option-0"]`, { timeout: 10000 });
  if (await page.$(`${pane} [data-key="live-ask-open"]`)) throw new Error('the single pane shows Answer on the ticket instead of the choices');
  if (await page.$eval(`${pane} [data-key="live-msg-to"]`, el => el.offsetWidth > 2).catch(() => false)) throw new Error('the Message to line still shows');
  // the clip opens the file choice
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), page.click(`${box} [data-attach]`)]);
  await chooser.setFiles({ name: 'notes.md', mimeType: 'text/markdown', buffer: Buffer.from('# Notes\nKeep the old name.\n') });
  // a screenshot pasted into the box, a file dropped on the pane (on the chat, not on the box)
  await page.evaluate(([b, png]) => {
    const dt = new DataTransfer();
    dt.items.add(new File([Uint8Array.from(atob(png), c => c.charCodeAt(0))], 'image.png', { type: 'image/png' }));
    document.querySelector(b + ' [data-live-msg-text]').dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
  }, [box, SHOT]);
  await page.evaluate(c => {
    const dt = new DataTransfer();
    dt.items.add(new File(['second file\n'], 'second.txt', { type: 'text/plain' }));
    const at = document.querySelector(c);
    for (const type of ['dragenter', 'dragover', 'drop']) at.dispatchEvent(new DragEvent(type, { dataTransfer: dt, bubbles: true, cancelable: true }));
  }, chat);
  await page.waitForFunction(t => document.querySelectorAll(t).length === 3 && !document.querySelector(t + ' progress:not([value="100"])'), tiles, { timeout: 5000 });
  const names = await page.$$eval(`${tiles} .attachment-name`, els => els.map(el => el.textContent));
  if (names[0] !== 'notes.md' || !/^Screenshot \d\d-\d\d\.png$/.test(names[1]) || names[2] !== 'second.txt') throw new Error('the previews read: ' + names.join(', '));
  if (!(await page.$(`${tiles}:nth-child(2) img`)) || !(await page.$(`${tiles}:nth-child(1) .attachment-kind`))) throw new Error('a picture shows no thumbnail, or a file no chip');
  // a file over the limit is refused in plain words and not added
  await page.evaluate(b => {
    const dt = new DataTransfer();
    dt.items.add(new File([new Uint8Array(26 * 1024 * 1024)], 'huge.png', { type: 'image/png' }));
    document.querySelector(b + ' [data-live-msg-text]').dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
  }, box);
  const err = await page.textContent(`${box} .attachment-error`);
  if (!/larger than 25 MB/.test(err) || (await page.$$(tiles)).length !== 3) throw new Error('a file over 25 MB was not refused plainly: ' + err);
  if (!(await page.isVisible(`${box} .composer-hint`))) throw new Error('after a refused file the box does not say its limits');
  // ORCH-1616: a file shows its kind and size in plain words, as in draft D ("Picture · 51 KB")
  const kinds = await page.$$eval(`${tiles} small`, els => els.map(e => e.textContent));
  if (!kinds.some(k => /^Picture · \d+ KB$/.test(k)) || !kinds.some(k => /^Text · \d+ KB$/.test(k))) throw new Error('the previews read ' + kinds.join(', '));
  if (attached.length || sent.length) throw new Error('something was sent before Send');
  await noSideways(page);
  // take one out, then send
  await page.click(`${tiles}:nth-child(1) .attachment-remove`);
  await page.waitForFunction(t => document.querySelectorAll(t).length === 2, tiles, { timeout: 3000 });
  await page.fill(`${box} [data-live-msg-text]`, 'Here is what I see.');
  await page.click(`${box} [data-key="live-msg-send"]`);
  await page.waitForFunction(t => document.querySelectorAll(t).length === 0, tiles, { timeout: 8000 });
  // ORCH-3929: the box empties at once (optimistic send); the files and the message reach orch a moment later
  for (const end = Date.now() + 8000; (attached.length < 2 || !sent.length) && Date.now() < end;) await page.waitForTimeout(100);
  if (attached.length !== 2 || attached[0] !== names[1] || attached[1] !== 'second.txt') throw new Error('the files put on the ticket: ' + attached.join(', '));
  if (sent.length !== 1 || !sent[0].startsWith('Here is what I see.\n\nI added 2 files to this ticket: ' + names[1] + ', second.txt.')) throw new Error('the message sent: ' + JSON.stringify(sent));
  const mine = `${chat} .live-chat-msg[data-w="y"]`;
  const shows = async where => {
    await page.waitForFunction(m => { const el = document.querySelectorAll(m); const last = el[el.length - 1];
      return last && /Here is what I see\./.test(last.textContent) && last.querySelectorAll('.live-chat-file').length === 2; }, mine, { timeout: 10000 })
      .catch(async () => { throw new Error(where + ': the chat reads ' + (await page.textContent(chat))); });
    if (/I added 2 files/.test(await page.textContent(chat))) throw new Error(where + ': the file line shows as words');
    if (!(await page.$(`${mine} .live-chat-file img`))) throw new Error(where + ': the sent picture has no thumbnail');
  };
  await shows('after Send');
  // ORCH-1616: the files that were sent show in the pane's Results (a pane without the Results column has none)
  await page.waitForFunction(p => { const sh = document.querySelector(p + ' [data-key="live-shelf"]'); return !sh || /second\.txt/.test(sh.textContent); }, pane, { timeout: 10000 })
    .catch(async () => { throw new Error('the sent files are not in Results: ' + await page.textContent(`${pane} [data-key="live-shelf"]`)); });
  // the sent message stays after a reload
  await page.reload();
  await mainHasText(page);
  await page.waitForSelector(chat, { timeout: 10000 });
  await shows('after a reload');
  // the picture: two previews waiting in the box under the sent message
  const [again] = await Promise.all([page.waitForEvent('filechooser'), page.click(`${box} [data-attach]`)]);
  await again.setFiles([{ name: 'home-390.png', mimeType: 'image/png', buffer: Buffer.from(SHOT, 'base64') },
    { name: 'test-run.log', mimeType: 'text/plain', buffer: Buffer.from('ok 1 adds a picture\n') }]);
  await page.waitForFunction(t => document.querySelectorAll(t).length === 2 && !document.querySelector(t + ' progress:not([value="100"])'), tiles, { timeout: 5000 });
  await newestWhole(page, 'with two files waiting');
  await layerTextScale(page, 'message box');
  await noSideways(page);  // ORCH-1362: an error toast with Try again keeps clear of the message box and its Send button (the check runs after)
  // #2560: the error toast is the test's own (nothing ends a session here); checked at once, then dismissed so the
  // picture shows the message box and no stray "Could not end" toast
  await page.evaluate(() => window.liveFail('Test error: this toast keeps clear of the message box.', 'x', () => {}));
  await page.waitForSelector('#ui-toasts .ui-toast button:text-is("Try again")', { timeout: 3000 });
  const covers = await toastCovers(page);
  if (covers) throw new Error(covers);
  await page.click('#ui-toasts .ui-toast button:text-is("Dismiss")');
  await page.waitForSelector('#ui-toasts .ui-toast', { state: 'detached', timeout: 3000 });
}

// Step 13 until the layer exists (crew task layer replaces the stand-in with the real layer): a small open dialog with
// a typed, unsent message in the keep place. Page changes by real links, Back, Forward, a deep link and a reload.
async function staysOpen(page, dash, width) {
  // ORCH-1568: the real layer, two panes side by side (one on a phone) and words typed in a pane's message box stay
  // while the page changes; the step ends on Review with the panes in sight (the old stand-in box is gone)
  const phone = width <= 720;
  const nav = hash => phone ? `.tabbar a[href="${hash}"]` : `.sidebar a[href="${hash}"]`;
  const go = async hash => {
    await page.locator(`${nav(hash)}:visible, a[href="${hash}"]:visible`).first().click();
    await page.waitForFunction(h => location.hash === h, hash, { timeout: 10000 });
    await mainHasText(page);
  };
  let want = 0;
  const kept = async where => {
    const st = await page.evaluate(() => ({ mark: window.softMark, hash: location.hash,
      kept: !!document.querySelector('#live-dock [data-key="live-panel"][data-kept="1"]'),
      panes: document.querySelectorAll('#live-dock .live-pane').length,
      typed: document.querySelector('#live-dock .live-pane .live-msg textarea')?.value,
      stray: [...document.querySelectorAll('body > dialog, #keep > dialog')].filter(d => d.open).length }));
    if (st.mark !== 'same page') throw new Error(`${where}: the page loaded again`);
    if (!st.kept) throw new Error(`${where}: the layer closed or was painted again`);
    if (st.panes !== want) throw new Error(`${where}: the layer shows ${st.panes} panes, not ${want}`);
    if (st.typed !== 'Not sent yet') throw new Error(`${where}: the typed text is gone`);
    if (st.stray) throw new Error(`${where}: a stray box floats over the page`);
    return st.hash;
  };
  await liveBarState(page);
  barAsk = true;  // the waiting tickets carry their open question, as in step 12: the card shows its answer buttons
  await page.goto(dash + '/#tickets');  // a deep link
  await mainHasText(page);
  // the steps share one browser: start with the layer at the bar, not where an earlier step left it (it is kept per browser)
  await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  await page.reload();  // reload keeps the page
  await mainHasText(page);
  if (await page.evaluate(() => location.hash) !== '#tickets') throw new Error('reload left the page');
  await page.waitForSelector('#live-dock[data-mode="bar"] #live-bar [data-key="live-open"]', { timeout: 10000 });
  await page.click('[data-key="live-open"]');
  await page.waitForFunction(() => document.querySelectorAll('#live-dock .live-pane').length === 1, null, { timeout: 5000 });
  want = 1;
  if (!phone) {
    await splitBeside(page, '#live-dock [data-key="live-split-right"]');
    await page.waitForFunction(() => document.querySelectorAll('#live-dock .live-pane').length === 2, null, { timeout: 5000 });
    want = 2;
  }
  await motionQuiet(page);
  await page.fill('#live-dock .live-pane .live-msg textarea', 'Not sent yet');
  await page.evaluate(() => { window.softMark = 'same page'; document.querySelector('#live-dock [data-key="live-panel"]').dataset.kept = '1'; });
  // a phone's sheet covers the page: its tab bar stays reachable under it
  await go('#home');
  await kept('Home');
  await go('#review');
  await kept('Review');
  // a full link ("/#tickets") is changed softly too, else it would load the page again: a link for the test only,
  // removed right after the click so no box stays over the page. Made and clicked in one go: the page (Review) can
  // paint its main part again a moment later and drop the link (ORCH-1629). A phone's sheet covers the top of the page.
  await page.evaluate(() => {
    const a = document.createElement('a');
    a.href = '/#tickets'; a.id = 'soft-full-link'; a.textContent = 'Tickets';
    document.querySelector('main').prepend(a);
    a.click();
  });
  await page.waitForFunction(() => location.hash === '#tickets', null, { timeout: 10000 });
  await page.evaluate(() => document.getElementById('soft-full-link')?.remove());
  await mainHasText(page);
  await kept('Tickets');
  await page.goBack();
  if (await kept('Back') !== '#review') throw new Error('Back did not go to Review');
  await page.goBack();
  if (await kept('Back twice') !== '#home') throw new Error('Back twice did not go to Home');
  await page.goForward();
  if (await kept('Forward') !== '#review') throw new Error('Forward did not go to Review');
  await mainHasText(page);
  await motionQuiet(page);
  // ORCH-1616 (owner): the Review badge, the Review heading and what the page lists are one number
  const nums = await page.evaluate(() => {
    const badge = document.querySelector('.sidebar a[href="#review"] .count, #tabbar [data-tab="review"] .count, .tabbar a[href="#review"] .count');
    const head = document.querySelector('main [data-key="heading"]');
    // ORCH-5059: "3 answers get work moving again. The other 2 can wait." (or "One other can wait."), with "1 result to look at." between: they add up
    const moving = head ? /(\d+) answers? gets? work moving again\.(?: (\d+) results? to look at\.)?(?: (One) other can wait\.| The other (\d+) can wait\.)?/.exec(head.innerText || '') : null;
    const line = moving ? [null, Number(moving[1]) + Number(moving[2] || 0) + (moving[3] ? 1 : Number(moving[4] || 0))]
      : head ? /(\d+) things? (?:needs?|waits?)/.exec(head.innerText || '')  // ORCH-2316 (R2 A): "N things need you."
      // ORCH-4905: on a phone the number stands in the row above the card ("2 of 4 need you", "1 needs you", "2 of 4" beside Undo)
      : /(\d+)(?: needs? you)?$/.exec((document.querySelector('.review-bar-list .meta')?.textContent || '').trim());
    const extra = document.querySelectorAll('[data-key="review-extra"] .card-row').length;
    const cards = Number(document.querySelector('[data-review-queue]')?.dataset.reviewTotal || 0);  // O-05: every waiting card, not only the five rows shown
    return { badge: Number(badge?.textContent || 0), line: line ? Number(line[1]) : 0, listed: extra + cards };
  });
  if (!(nums.badge === nums.line && nums.line === nums.listed)) throw new Error(`Review badge ${nums.badge}, heading ${nums.line}, listed ${nums.listed}: they must agree`);
  await noSideways(page);
}

// The bar is one row that never wraps and stays inside the page.
async function barIsOneRow(page) {
  const r = await page.evaluate(() => {
    const bar = document.getElementById('live-bar'), sw = bar && bar.querySelector('.lbar-sw');
    if (!bar) return { missing: true };
    const tops = [...sw.children].map(c => Math.round(c.getBoundingClientRect().top));
    const box = bar.getBoundingClientRect();
    return { rows: new Set(tops).size, cut: sw.scrollWidth - sw.clientWidth, h: box.height, bottom: box.bottom, vh: innerHeight };
  });
  if (r.missing) throw new Error('the bar is not under the page');
  if (r.rows > 1 || r.cut > 1) throw new Error(`the bar wraps or cuts (${r.rows} rows, ${r.cut} px cut)`);
  if (r.h > 64) throw new Error(`the bar is ${r.h} px high, more than one row`);
  if (r.bottom > r.vh + 1) throw new Error('the bar is below the screen');
}

// The terminal bridge's stream (GET /api/term/stream) needs the sign-in, which the click-through does not have: a
// pane that shows Terminal gets a stand-in stream with a fake screen, so no step reads a refusal (ORCH-880).
async function fakeTermStream(page, allowed = true, cols = 80) {
  const screen = { cols, rows: 24, data: Buffer.from(TERM_SCREEN, 'utf8').toString('base64'), allowed };
  // the stream stays open like the bridge's (a routed answer would end and make the page reconnect): a stand-in
  // EventSource for this one address sends hello and the screen once
  await page.addInitScript(sc => {
    const Real = window.EventSource;
    window.EventSource = function (url) {
      if (!/\/api\/term\/stream\?/.test(String(url))) return new Real(url);
      const on = {}, es = { readyState: 1, url: String(url), addEventListener: (t, f) => { on[t] = f; }, close() { es.readyState = 2; } };
      window.termStreams = (window.termStreams || []).concat(es.url);
      setTimeout(() => { on.hello?.({ data: JSON.stringify({ typing_allowed: sc.allowed !== false, page: 'pg-ct' }) }); on.screen?.({ data: JSON.stringify(sc) }); }, 50);
      return es;
    };
  }, screen);
  // one page types at a time (ORCH-883): a click into the screen claims it; the stand-in always says yes
  await page.route('**/api/term/typing', route => route.fulfill({ json: {} }));
  // a watching page sizes the helper's screen to its box (ORCH-1758; also in watch only, ORCH-2461): the stand-in takes it
  // (step 22 routes it again to count the sizes; the later route wins)
  await page.route('**/api/term/size', route => route.fulfill({ json: {} }));
}

// Focus, for the steps after step 3: the same dressing of the page's state as focusIsNew
// (the live-session add-on), plus the one ticket of the test workspace marked as having a working helper.
async function liveFocus(page, cols = 80) {
  let one = null;
  await fakeTermStream(page, true, cols);
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    const first = (st.tickets || [])[0];
    if (first) st.runs = { ...(st.runs || {}), [first.id]: { running: true, state: 'alive' } };
    if (first && !first.key) first.key = 'ORCH-238';  // the test ticket has no key; the pane shows the key, never the raw id
    if (first) one = { id: first.id, key: first.key, title: first.title };
    route.fulfill({ response: res, json: st });
  });
  // the live sessions API (ORCH-359) says the same: the first ticket has a working session
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, sessions: one ? [{ ...one,
    status: 'working', word: 'Working', detail: 'Running the tests', waiting_on: [], question: null, lines: ['⏺ Running the tests'],
    tool: 'Claude Code', model: 'Opus', mode: 'live', opened_at: null, open_seconds: 1500, idle_seconds: null, closes_in_seconds: 3600,
    last_at: null }] : [] } }));
  await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html',
    body: '<!doctype html><title>Focus</title><main>Today\'s Focus</main>' }));
}

// Step 22: the terminal view (ORCH-744) on the terminal bridge (ORCH-743). The stream (GET /api/term/stream) is fake
// data here; what is typed and the sizes are only recorded. Watching only first: keys send nothing; a click into the
// screen turns typing on; a paste goes in at once without a question; Ctrl+C with a selection copies instead of stopping.
const TERM_SCREEN = ['\x1b[1m⏺ \x1b[0mRunning the tests for the export.', '  \x1b[32m✔\x1b[0m counts skills per day \x1b[2m(41 ms)\x1b[0m',
  '  \x1b[32m✔\x1b[0m empty workspace shows zero', '  \x1b[31m✖\x1b[0m week view adds up to the day view', '',
  '\x1b[7m> \x1b[0m'].join('\r\n');
// W-002 improve (owner: "it should fit to the screen it has"): the terminal is never wider than its pane and never
// scrolls sideways, also while the helper's screen is wider than the box (the stand-in never answers a size).
async function termFits(page, pane, where) {
  const m = await page.$eval(pane, p => {
    const s = p.querySelector('.term-screen'), x = s && s.querySelector('.xterm-screen');
    if (!s || !x) return null;
    const sb = s.getBoundingClientRect(), xb = x.getBoundingClientRect(), pb = p.getBoundingClientRect();
    return { over: s.scrollWidth - s.clientWidth, right: Math.round(xb.right - sb.right), out: Math.round(sb.right - pb.right), x: Math.round(xb.width), box: s.clientWidth };
  });
  if (!m) throw new Error(`no terminal in the pane (${where})`);
  if (m.over > 1 || m.right > 1 || m.out > 1) throw new Error(`the terminal is wider than its pane (${where}): ${JSON.stringify(m)}`);
}
async function terminalView(page, dash, width) {
  const typed = [], sizes = [];
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  await liveFocus(page, 200);  // with the stand-in stream (fakeTermStream): the helper's own 200 x 24, as a real one starts wide
  await page.route('**/api/term/input', route => { typed.push(route.request().postDataJSON().data); route.fulfill({ json: {} }); });
  await page.route('**/api/term/size', route => { sizes.push(route.request().postDataJSON()); route.fulfill({ json: {} }); });
  await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.click('[data-key="live-open"]');
  await page.waitForSelector('[data-key="live-pane"]', { timeout: 5000 });
  // a ticket's pane shows the terminal in Terminal view (Chat | Terminal: in the header, or in More when the pane is
  // narrow); before that switch is on develop, the plain terminal session shows it (it has no chat view)
  let pane = '.live-pane';
  if (await page.$('[data-key="live-view-term"]')) await page.click('[data-key="live-view-term"]');
  else if (await page.$('[data-key="live-pane-more"]') && await (async () => { await page.click('[data-key="live-pane-more"]'); return !!await page.$('[data-key="live-more-view"]'); })()) await page.click('[data-key="live-more-view"]');
  else {
    await page.keyboard.press('Escape').catch(() => {});
    const id = 't_ntterm001', made = [];
    let last = null;
    const dress = st => { st.sessions = made.map(() => ({ id, kind: 'terminal', title: 'Plain terminal', open: true })); st.settings = { ...(st.settings || {}), terminal_typing_on: true }; st.rev = 'pt-' + made.length; last = st; return st; };
    await page.route(/\/api\/state(\?.*)?$/, async route => {
      const res = await route.fetch();
      if (res.status() !== 200) return route.fulfill({ response: res });
      const st = await res.json();
      st.addons = [...(st.addons || []).filter(a => a.name !== 'focus'), { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
        description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true }, dashboard: { label: 'Focus', icon: 'target', order: 20 } }];
      st.settings = { ...(st.settings || {}), focus_preview_on: true };
      route.fulfill({ response: res, json: st.unchanged && last ? dress({ ...last }) : dress(st) });
    });
    await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, sessions: made.map(() => ({ id, key: '', title: 'Plain terminal',
      kind: 'terminal', status: 'idle', word: 'Open', detail: '', waiting_on: [], question: null, lines: [], tool: null, model: null, mode: null,
      opened_at: null, open_seconds: null, idle_seconds: null, closes_in_seconds: null, last_at: null, pinned: true, name: null })) } }));
    await page.route('**/api/act', async route => {
      const body = route.request().postDataJSON();
      if (body.op !== 'session.new' || body.args.kind !== 'terminal') return route.continue();
      made.push(id);
      route.fulfill({ json: dress({ ...last }) });
    });
    await page.reload();  // the page reads the dressed state from the start
    await mainHasText(page);
    await page.waitForSelector('#live-bar [data-lbar-new]', { timeout: 10000 });
    await page.click('#live-bar [data-lbar-new]');
    await page.click('#live-bar [data-lbar-kind="terminal"]');
    pane = `#live-dock .live-pane[data-session="${id}"]`;
    await page.waitForSelector(pane, { timeout: 10000 });
  }
  await page.waitForSelector(pane + ' .term[data-state="live"] .xterm canvas', { timeout: 5000 });
  if (!(await page.evaluate(() => window.termStreams || [])).some(u => /\/api\/term\/stream\?ticket=t_/.test(u))) throw new Error('the pane did not open the bridge stream');
  const term = pane + ' .term', box = pane + ' .term .xterm-screen';
  if (await page.$eval(term, el => el.dataset.typing) !== 'off') throw new Error('the terminal did not start watching only');
  await page.waitForTimeout(300);  // the box size went out; the stand-in never answers it, so the wide screen stays
  await termFits(page, pane, `watching at ${width}`);
  // the screen text, read back through Copy (the screen is drawn on a canvas). The tools sit in the pane header
  // (.live-term-tools), and Copy is hidden in a pane under 480 px: press it through the DOM there.
  await page.$eval(pane + ' [data-key="term-copy"]', el => el.click());
  if (!/week view adds up/.test(await page.evaluate(() => navigator.clipboard.readText()))) throw new Error('Copy did not copy the helper\'s screen');
  // watching only: a key with the keyboard elsewhere sends nothing
  await page.keyboard.type('x');
  await page.waitForTimeout(150);
  if (typed.length) throw new Error('keys went out while watching only');
  // a click into the screen starts typing (no switch), then a command
  await page.click(pane + ' .term-screen');
  await page.waitForFunction(t => document.querySelector(t)?.dataset.typing === 'on', term, { timeout: 3000 }).catch(() => { throw new Error('a click into the screen did not turn typing on'); });
  if (await page.$(pane + ' [data-key="term-type"][hidden]')) throw new Error('the keyboard icon is hidden while typing');
  // the keys go where the screen has the keyboard: wait for it, then for what went out (a busy first width is slow)
  await page.waitForFunction(t => document.activeElement?.matches(t + ' .xterm-helper-textarea'), term, { timeout: 3000 });
  await page.keyboard.type('ls');
  await page.keyboard.press('Enter');
  for (let i = 0; i < 20 && typed.join('') !== 'ls\r'; i++) await page.waitForTimeout(100);
  if (typed.join('') !== 'ls\r') throw new Error(`typing sent ${JSON.stringify(typed)}`);
  // a paste goes in at once as one block, with no question and no Enter at its end
  await page.$eval(term + ' .xterm-helper-textarea', el => { const d = new DataTransfer(); d.setData('text/plain', 'echo one\necho two\n'); el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true })); });
  for (let i = 0; i < 20 && !/echo two/.test(typed.join('')); i++) await page.waitForTimeout(100);
  if (await page.$(term + ' .term-ask, ' + pane + ' [data-key="term-paste-go"]')) throw new Error('a paste still asks a question');
  const pasted = typed.join('').slice(3);
  if (!/^echo one\r?echo two$/.test(pasted)) throw new Error(`the paste did not go in as one block without its last Enter: ${JSON.stringify(typed)}`);
  const sentBefore = typed.join('');
  // select text with the mouse and press Ctrl+C: it copies, nothing goes to the helper
  const r = await page.$eval(box, el => { const b = el.getBoundingClientRect(); return { x: b.x, y: b.y }; });
  await page.mouse.move(r.x + 4, r.y + 4);
  await page.mouse.down();
  await page.mouse.move(r.x + 200, r.y + 30, { steps: 5 });
  await page.mouse.up();
  await page.keyboard.press('Control+c');
  await page.waitForTimeout(150);
  if (typed.join('') !== sentBefore) throw new Error(`Ctrl+C with a selection went out: ${JSON.stringify(typed)}`);
  // the screen follows its box while typing (desktop: the pane is a different size than 80 x 24)
  await page.waitForTimeout(400);
  if (width > 720 && !sizes.length) throw new Error('no new size went to the helper while typing');
  if (sizes.some(z => !(z.cols >= 10 && z.cols <= 500 && z.rows >= 3 && z.rows <= 300))) throw new Error(`a size out of range: ${JSON.stringify(sizes)}`);
  await page.click(pane + ' .term-screen');
  await noSideways(page);
  await termFits(page, pane, `typing at ${width}`);
  if (width > 720) {  // W-002 improve: the left menu closed, and a narrow desktop window (1024)
    await page.click('#side-toggle');
    await page.waitForTimeout(400);
    await termFits(page, pane, `menu closed at ${width}`);
    await page.click('#side-toggle');
    const was = page.viewportSize();
    await page.setViewportSize({ width: 1024, height: 768 });
    await page.waitForTimeout(400);
    await termFits(page, pane, `1024 (from ${width})`);
    await page.setViewportSize(was);
    await page.waitForTimeout(300);
  }
}

// Step 10: the layer in every place, kept across a page change and a reload.
// ORCH-4701 (the chat comes along beside the page): a layer never placed opens on the right on a desktop, at the bottom on a phone
const firstPlace = width => (width > 720 ? 'right' : 'bottom');
// Moves an open layer from the right to the bottom with a pane's place menu (steps that check the bottom split).
async function toBottom(page) {
  if (!(await page.$('#live-dock[data-mode="right"]'))) return;
  const pane = '#live-dock .live-pane';
  if (await page.$(pane + ' [data-key="live-pane-place"]')) await page.click(pane + ' [data-key="live-pane-place"]');
  else await page.click(pane + ' [data-key="live-pane-more"]');
  await page.click('#live-dock .live-pane .live-pop [data-live="place"][data-mode="bottom"]');
  await page.waitForSelector('#live-dock[data-mode="bottom"] .live-panel[data-mode="bottom"]', { timeout: 5000 });
}
async function layer(page, dash, width) {
  const phone = width <= 720;
  const panel = m => `#live-dock[data-mode="${m}"] .live-panel[data-mode="${m}"]`;
  const press = async key => { await page.keyboard.press(key); await page.waitForTimeout(50); };
  await liveFocus(page);
  // start with nothing kept, without an extra page load (the reload below must keep what this step chose)
  await page.addInitScript(() => { try { if (!sessionStorage.getItem('fd10')) { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); sessionStorage.setItem('fd10', '1'); } } catch (e) { /* none */ } });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  // the bar: the bar task's #live-bar when it is there, else the layer's own minimal bar
  await page.waitForSelector('#live-dock[data-mode="bar"] :is(#live-bar, [data-key="live-bar"])', { timeout: 10000 });
  if (await page.$('[data-key="live-panel"]')) throw new Error('the layer opened by itself');
  // open from the bar: where it opens first (ORCH-1643: on the right under 1600 px wide), the page stays usable
  await page.click('[data-key="live-open"]');
  await page.waitForSelector(panel(firstPlace(width)), { timeout: 5000 });
  await page.click('[data-key="live-pane"] [data-key="live-status"]');  // Open ticket is in the status popover now
  await page.waitForSelector('[data-key="live-status-menu"] [data-key="live-open-ticket"]');
  await page.keyboard.press('Escape');
  if (await page.$eval('[data-key="live-pane"] .live-ph', el => /\bt_[A-Za-z0-9]+/.test(el.textContent))) throw new Error('the pane shows the raw ticket id');
  if (!await page.$eval('[data-key="live-pane"] .key', el => el.textContent.trim() === 'ORCH-238')) throw new Error('the pane does not show the ticket key');
  // the page changes, the layer stays. A lone chat on the right follows the page (ORCH-4701: Review shows its card's chat
  // and the line above it), so there it must stay open in its place; at the bottom it is the same element, never painted again
  const pages = async after => {
    for (const hash of ['#tickets', '#review', '#home']) {
      await page.evaluate(h => { location.hash = h; }, hash);
      await mainHasText(page);
      await after(hash);
    }
  };
  if (!phone) await pages(async hash => { if (!await page.$(panel('right'))) throw new Error(`the layer on the right did not stay open on ${hash}`); });
  await toBottom(page);  // the places below start from the bottom
  await page.waitForTimeout(600);  // the move has ended; the next paint draws the pane header for its new width
  await page.evaluate(() => window.LiveSessions.refresh());
  await page.evaluate(() => { location.hash = '#tickets'; });
  await mainHasText(page);
  await page.$eval('[data-key="live-panel"]', el => { el.dataset.kept = '1'; });
  await pages(async hash => { if (!await page.$('[data-key="live-panel"][data-kept="1"]')) throw new Error(`the layer did not stay open when the page changed (${hash})`); });
  // place: right (a phone has no right; it stays at the bottom)
  await page.click('[data-key="live-place"]');
  await page.waitForSelector('[data-key="live-place-menu"]');
  const right = await page.$('[data-key="live-place-menu"] [data-mode="right"]');
  // a phone shows Right panel greyed with its reason ("Use a wider window"), never as a choice
  if (phone && right && !await right.isDisabled()) throw new Error('a phone offers the right edge');
  if (!phone) {
    await right.click();
    await page.waitForSelector(panel('right'), { timeout: 5000 });
    const [box, main] = await page.evaluate(() => [document.querySelector('.live-panel').getBoundingClientRect().left,
      document.querySelector('#content').getBoundingClientRect().right]);
    if (main > box + 1) throw new Error('the right panel covers the page');
  } else await press('Escape');
  const docked = phone ? 'bottom' : 'right';
  // full screen; Esc goes back one step at a time: full screen, the panel, the bar
  // a compact pane (on the right, on a phone) keeps Full screen in More (ORCH-463)
  await fullScreen(page, '#live-dock .live-pane');
  await page.waitForSelector(panel('full'), { timeout: 5000 });
  // the page behind full screen takes no keyboard (ORCH-340)
  if (!(await page.evaluate(() => document.getElementById('content').inert))) throw new Error('the page behind full screen still takes Tab');
  await press('Escape');
  await page.waitForSelector(panel(docked), { timeout: 5000 });
  if (await page.evaluate(() => document.getElementById('content').inert)) throw new Error('the page stayed inert after full screen');
  await press('Escape');
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  if (await page.$('[data-key="live-panel"]')) throw new Error('Esc left the panel open');
  // Open brings it back where it was; minimise leaves only the bar
  await page.click('[data-key="live-open"]');
  await page.waitForSelector(panel(docked), { timeout: 5000 });
  await page.click('#live-dock .live-pane [data-key="live-pane-more"]');  // Bar only is in More (ORCH-2199)
  await page.click('[data-key="live-more-menu"] [data-live="place"][data-mode="bar"]');
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  // closed to the side: a slim edge; it opens where it was last
  await page.click('[data-key="live-place"]');
  await page.click('[data-key="live-place-menu"] [data-mode="side"]');
  await page.waitForSelector('#live-dock[data-mode="side"] [data-key="live-edge"]', { timeout: 5000 });
  if (await page.isVisible('#live-dock :is(#live-bar, [data-key="live-bar"])')) throw new Error('the bar still shows with the layer closed to the side');
  await page.click('[data-key="live-edge"]');
  await page.waitForSelector(panel(docked), { timeout: 5000 });
  // size by keyboard, then a reload: same place, same size
  await page.focus('[data-live-grip]');
  await press(phone ? 'ArrowUp' : 'ArrowLeft');
  await press(phone ? 'ArrowUp' : 'ArrowLeft');
  const size = () => page.$eval('.live-panel', (el, w) => Math.round(w ? el.offsetWidth : el.offsetHeight), !phone);
  const before = await size();
  await page.reload();
  await mainHasText(page);
  await page.waitForSelector(panel(docked), { timeout: 10000 });
  const after = await size();
  if (Math.abs(after - before) > 1) throw new Error(`the size was not kept (${before} px before the reload, ${after} px after)`);
  // the picture: the place menu open, as in draft D
  await page.click('[data-key="live-place"]');
  await page.waitForSelector('[data-key="live-place-menu"]');
  await noSideways(page);
}

// Step 12: the split. The test workspace has one ticket, so the step uses the bar's 24 sessions of draft D (step 9).
// Every pane has Full screen, Split right, Split down, Pin, Close and More; narrow panes keep Split and Pin in More (ORCH-2199).
// Step 26 (ORCH-363): the History tab of a pane lists the ticket's earlier sessions (the last 10, newest first) and
// Reopen starts the helper on one. The list comes from GET /api/sessions/<ticket>; here it is fake data, and the
// Reopen action is caught before orch so nothing starts. The ticket has no working helper, so Reopen can be pressed.
async function history(page, dash) {
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  let tid = '', st0 = null;
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    const first = (st.tickets || [])[0];
    if (first) { tid = first.id; if (!first.key) first.key = 'ORCH-189'; st0 = st; }  // a full state, for the fake Reopen answer
    route.fulfill({ response: res, json: st });
  });
  await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html',
    body: '<!doctype html><title>Focus</title><main>Today\'s Focus</main>' }));
  const at = h => new Date(Date.now() - h * 3600e3).toISOString();
  const rows = [
    { id: 's-now', label: 'Helper', last_used: at(1), title: 'Write the summary from the survey answers', turns: 24, current: true, reopenable: false },
    { id: 's-mon', label: 'Helper', last_used: at(30), title: 'Read the survey answers and group them', turns: 12, current: false, reopenable: true },
    { id: 's-old', label: 'Helper', last_used: at(200), title: 'First draft of the newsletter', turns: 1, current: false, reopenable: true },
    { id: 's-gone', label: 'Helper', last_used: at(400), title: '', turns: 0, current: false, reopenable: false },
  ];
  await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: rows } }));
  let asked = null;
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op !== 'session.reopen') return route.fallback();
    asked = body.args;
    route.fulfill({ json: st0 });
  });
  await page.addInitScript(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 10000 });
  await page.evaluate(id => window.LiveLayer.open(id), tid);
  const pane = '#live-dock .live-pane';
  // History is only in the pane's More menu (no History button in the header any more)
  const toggle = async (dom = false) => {
    const press = sel => dom ? page.$eval(sel, el => el.click()) : page.click(sel);
    await page.waitForSelector(pane + ' [data-key="live-pane-more"]', { timeout: 5000 });
    if (await page.$(pane + ' [data-key="live-history"]')) throw new Error('the pane header still has a History button');
    await press(pane + ' [data-key="live-pane-more"]');
    await page.waitForSelector(pane + ' [data-key="live-history-item"]', { timeout: 5000 });
    await press(pane + ' [data-key="live-history-item"]');
  };
  await toggle();
  await page.waitForSelector(pane + ' .live-hist-row', { timeout: 5000 });
  if (await page.$(pane + ' [data-key="live-more-menu"]')) throw new Error('the More menu stayed open after History');
  const seen = await page.$$eval(pane + ' .live-hist-row', els => els.map(el => ({
    t: el.querySelector('.live-hist-t').textContent, f: el.querySelector('.live-hist-f').textContent,
    use: !!el.querySelector('.chip'), reopen: !!el.querySelector('button'), off: !!el.querySelector('button[disabled]') })));
  if (seen.length !== 4) throw new Error(`the History tab shows ${seen.length} sessions, not 4`);
  if (!seen[0].use || seen[0].reopen) throw new Error('the session in use is not marked In use');
  if (!seen[1].reopen || !seen[2].reopen || seen[1].off) throw new Error('an earlier session has no Reopen');
  if (seen[3].reopen || !/Not on this computer/.test(seen[3].f)) throw new Error('a session that is not on this computer offers Reopen');
  if (seen[2].f.indexOf('1 message ') !== 0) throw new Error(`the plural is wrong: ${seen[2].f}`);
  await noSideways(page);
  await page.click(pane + ' .live-hist-row:nth-child(2) [data-live-hist="reopen"]');
  await page.waitForFunction(() => !document.querySelector('#live-dock .live-pb-hist'), null, { timeout: 5000 });
  if (!asked || asked.session !== 's-mon' || asked.ticket !== tid) throw new Error('Reopen did not ask orch for that session: ' + JSON.stringify(asked));
  // open it again for the picture (the "continues that conversation" toast may sit over the pane's corner)
  await toggle(true);
  await page.waitForSelector(pane + ' .live-hist-row', { timeout: 5000 });
}

// Step 14 (ORCH-362): the Start choice of a ticket with no helper. Continue the last conversation, a fresh start on a
// tool and model (the usual ones preselected), or reopen an earlier session; the helper places in use and the line.
// The tools, places and earlier sessions are fake data; run.start and ticket.model are caught before orch, so
// nothing starts. Then every place is taken: the line shows and a start answers that it waits in line.
async function startChoice(page, dash) {
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  let tid = '', st0 = null, full = false;
  const others = n => Object.fromEntries(Array.from({ length: n }, (_, i) => ['t_other' + i, { running: true, claim: { mode: 'live' } }]));
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    // always the full state (never "unchanged since"), so the fake places below reach the page
    const res = await route.fetch({ url: route.request().url().replace(/\?.*$/, '') });
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    st.rev = 'fake-' + (full ? 'full' : 'free');
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    st.settings = { ...(st.settings || {}), live_max: full ? 4 : 6,
      agents: [{ name: 'claude', label: 'Claude Code', found: true, chosen: true, models: true },
        { name: 'codex', label: 'Codex', found: true, chosen: false, models: false }] };
    const first = (st.tickets || [])[0];
    if (first) { tid = first.id; if (!first.key) first.key = 'ORCH-189'; first.model = { name: 'sonnet', by: 'orch' }; }
    // the two earlier sessions below are the ticket's own (orch run history lists only those): a ticket with none
    // never ran, and the page does not ask for its sessions (ORCH-3673)
    if (first) first.sessions = [{ id: 's-mon', agent: 'claude', host: 'here', last_used: new Date(Date.now() - 30 * 3600e3).toISOString(),
      earlier: [{ id: 's-old', last_used: new Date(Date.now() - 200 * 3600e3).toISOString() }] }];
    // a ticket that waits for nobody: one that waits opens with "Why it waits" first (ORCH-2201, unit tests in
    // workspace/src/orch_ui/tests/start-choice-dom.test.mjs); this step is the plain Start choice
    if (first) { first.questions = (first.questions || []).filter(q => q && (q.answer != null || q.kind != null)); if (first.status === 'review') first.status = 'open'; }
    st.runs = { ...Object.fromEntries(Object.entries(st.runs || {}).filter(([k]) => k !== tid)), ...others(4) };
    st.start_line = full ? { waiting: ['t_other8', 't_other9'], why: '4 helpers are working at once, the most you allowed', limit: 4 } : null;
    st0 = st;
    route.fulfill({ response: res, json: st });
  });
  await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html',
    body: '<!doctype html><title>Focus</title><main>Today\'s Focus</main>' }));
  const at = h => new Date(Date.now() - h * 3600e3).toISOString();
  const rows = [
    { id: 's-mon', label: 'Claude Code', last_used: at(30), title: 'Read the survey answers and group them', turns: 12, current: false, reopenable: true },
    { id: 's-old', label: 'Claude Code', last_used: at(200), title: 'First draft of the newsletter', turns: 1, current: false, reopenable: true },
  ];
  await page.route(/\/api\/sessions\/t_[a-z0-9]+$/, route => route.fulfill({ json: { available: true, sessions: rows } }));
  // the Start buttons ask for their tickets' earlier sessions together (ORCH-4273: GET /api/sessions/many?ids=a,b)
  await page.route(/\/api\/sessions\/many\?ids=/, route => {
    const ids = (new URL(route.request().url()).searchParams.get('ids') || '').split(',').filter(Boolean);
    route.fulfill({ json: { lists: Object.fromEntries(ids.map(id => [id, { available: true, sessions: rows }])) } });
  });
  const asked = [];
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (!['run.start', 'ticket.model', 'session.reopen'].includes(body.op)) return route.continue();
    asked.push(body);
    if (full && body.op === 'run.start') return route.fulfill({ status: 422, contentType: 'text/plain',
      body: '4 helpers are working at once, the most you allowed. ORCH-189 waits in line and starts when one is finished.' });
    route.fulfill({ json: st0 });
  });
  await page.addInitScript(() => { try { localStorage.removeItem('orch.live.layer'); } catch (e) { /* none */ } });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 10000 });
  await page.evaluate(id => window.LiveLayer.open(id), tid);
  // a ticket that ran opens with its stopped chat (ORCH-3272); its Fresh start opens the Start choice
  await page.click('#live-dock [data-key="live-fresh"]', { timeout: 8000 });
  // ORCH-475: the pane shows the kit's Start choice (kit/start-choice.js inline): compact rows, tool and model as small
  // pickers, the newest earlier session with Show more; after a start it stays Starting… and greys every choice with why.
  const pane = '#live-dock .live-pane [data-key="live-start"]';
  await page.waitForSelector(pane + ' [data-key="start-earlier"] .live-hist-row', { timeout: 8000 });
  const seen = await page.$eval(pane, el => ({
    places: el.querySelector('.live-places')?.textContent || '',
    cont: el.querySelector('[data-key="start-continue"]')?.textContent || '',
    tool: (s => s ? [s.value, [...s.options].map(o => o.textContent)] : null)(el.querySelector('select[data-start-pick="tool"]')),
    model: el.querySelector('select[data-start-pick="model"]')?.value || '',
    earlier: el.querySelectorAll('[data-key="start-earlier"] .live-hist-row [data-start="reopen"]').length }));
  if (seen.places !== '4 of 6 places in use') throw new Error('places: ' + seen.places);
  if (!/Continue where it stopped/.test(seen.cont) || !/from /.test(seen.cont)) throw new Error('no Continue with the last conversation: ' + seen.cont);
  if (JSON.stringify(seen.tool) !== JSON.stringify(['claude', ['Claude Code', 'Codex']])) throw new Error('tools: ' + JSON.stringify(seen.tool));
  if (seen.model !== 'sonnet') throw new Error('the usual model is not preselected: ' + seen.model);
  if (seen.earlier !== 2) throw new Error(`${seen.earlier} earlier sessions offer Reopen, not 2`);
  // the choice opens at its top and is back there after a start, never under the pane header (ORCH-1361)
  const atTop = () => page.$eval(pane, el => el.closest('.live-pb')?.scrollTop || 0);
  if (await atTop()) throw new Error('the Start choice does not open at its top');
  await layerTextScale(page, 'Start choice');
  await noSideways(page);
  // one click starts fresh with the usual tool and model: only run.start --fresh goes to orch. The pane is scrolled
  // to its end first, as a person reaching a lower button in a short pane would (the start must bring it back up)
  await page.$eval(pane, el => { const pb = el.closest('.live-pb'); if (pb) pb.scrollTop = pb.scrollHeight; });
  await page.click(pane + ' [data-start="fresh"]');
  await page.waitForTimeout(500);
  if (asked.length !== 1 || asked[0].op !== 'run.start' || !asked[0].args.fresh || asked[0].args.agent) throw new Error('one-click fresh start: ' + JSON.stringify(asked));
  // the faked start never shows a helper: the choice stays Starting… and every choice is greyed and says why
  const busy = await page.$eval(pane, el => ({
    busy: !!el.querySelector('.live-start[aria-busy="true"]'),
    greyed: [...el.querySelectorAll('[data-start="continue"],[data-start="fresh"]')].every(b => b.disabled && /The helper is starting\./.test(document.getElementById(b.getAttribute('aria-describedby'))?.textContent || '')) }));
  if (!busy.busy || !busy.greyed) throw new Error('after a start the choice is not Starting… with reasons: ' + JSON.stringify(busy));
  if (await atTop()) throw new Error('after a start the Start choice is not shown from its top');
  await page.click(pane + ' [data-start="continue"]', { force: true, timeout: 2000 }).catch(() => {});
  if (asked.length !== 1) throw new Error('a second click while Starting… sent another start: ' + JSON.stringify(asked));
  await noSideways(page);
}

// Step 16, second part (ORCH-362): the status pill of a working session's pane opens a popover with the model choice;
// the same popover says the model, open time and when it closes (ORCH-2199). The running helper and its live data are
// fake and ticket.model is caught before orch.
async function toolModel(page, dash) {
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  let tid = '', st0 = null;
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch({ url: route.request().url().replace(/\?.*$/, '') });
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    st.rev = 'fake-tool-model';
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    st.settings = { ...(st.settings || {}), 
      agents: [{ name: 'claude', label: 'Claude Code', found: true, chosen: true, models: true }] };
    const first = (st.tickets || [])[0];
    if (first) {
      tid = first.id; if (!first.key) first.key = 'ORCH-247';
      first.model = { name: 'opus', by: 'orch' };
      first.warmth = { seconds_left: 42 * 60 };
      st.runs = { ...(st.runs || {}), [tid]: { ticket: tid, running: true, state: 'alive', pending: [],
        claim: { agent: 'claude', mode: 'live', run: 'r-fake', started_at: new Date(Date.now() - 96 * 60e3).toISOString(),
          live: { state: 'idle', since: new Date(Date.now() - 18 * 60e3).toISOString() } } } };
    }
    st0 = st;
    route.fulfill({ response: res, json: st });
  });
  await page.route('**/addon/focus/**', route => route.fulfill({ contentType: 'text/html',
    body: '<!doctype html><title>Focus</title><main>Today\'s Focus</main>' }));
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, sessions: tid ? [{ id: tid,
    key: 'ORCH-247', title: 'Tool and model', status: 'idle', word: 'Idle', detail: '', waiting_on: [], question: null, lines: [],
    tool: 'Claude Code', model: 'Opus', mode: 'live', opened_at: null, open_seconds: 96 * 60, idle_seconds: 18 * 60,
    closes_in_seconds: 42 * 60, last_at: null }] : [] } }));
  const asked = [];
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op !== 'ticket.model') return route.continue();
    asked.push(body);
    route.fulfill({ json: st0 });
  });
  await page.addInitScript(() => { try { localStorage.removeItem('orch.live.layer'); } catch (e) { /* none */ } });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.waitForFunction(() => window.LiveLayer && document.getElementById('live-dock'), null, { timeout: 10000 });
  await page.evaluate(id => window.LiveLayer.open(id), tid);
  // ORCH-2199: the model, open time and how long it stays sit in the popover of the status pill; no meta line, no model row
  const pick = '[data-key="live-status-menu"] [data-key="live-model-pick"]';
  const status = '#live-dock .live-pane [data-key="live-status"]';
  await page.waitForSelector(status, { timeout: 8000 });
  if (await page.$('#live-dock .live-pane [data-live-meta], #live-dock .live-pane [data-key="live-model-row"]')) throw new Error('the pane still has a meta line or a model row');
  await page.click(status);
  await page.waitForSelector(pick, { timeout: 3000 });
  const stat = await page.$eval('[data-key="live-status-menu"]', el => el.textContent.replace(/\s+/g, ' '));
  if (!/Open ?1 h 36 min/.test(stat) || !/Closes in 42 min if left idle/.test(stat)) throw new Error('the status popover reads: ' + stat);
  if ((await page.$eval(pick + ' [aria-pressed="true"]', el => el.textContent)) !== 'Opus') throw new Error('the model choice does not mark Opus');
  if (await page.$('#live-dock [data-key="live-start"]')) throw new Error('a working session offers the Start choice');
  await noSideways(page);
  await page.click('#live-dock [data-live-model="haiku"]');
  await page.waitForFunction(() => !document.querySelector('#live-dock [data-key="live-status-menu"]'), null, { timeout: 3000 });
  if (asked.length !== 1 || asked[0].args.model !== 'haiku' || asked[0].args.ticket !== tid) throw new Error('the new model did not go to orch: ' + JSON.stringify(asked));
  // open the popover again for the picture
  await page.click(status);
  await page.waitForSelector(pick, { timeout: 3000 });
}

async function split(page, dash, width) {
  const phone = width <= 720;
  const panes = () => page.$$eval('#live-dock .live-pane', els => els.map(el => {
    const r = el.getBoundingClientRect();
    return { key: el.dataset.session, on: el.dataset.on !== undefined, tight: el.dataset.tight !== undefined, x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) };
  }));
  const count = async n => {
    await page.waitForFunction(k => document.querySelectorAll('#live-dock .live-pane').length === k, n, { timeout: 5000 });
    await motionQuiet(page);  // the panes slide to their new place (step 23): measure where they end
    return panes();
  };
  const inPane = (key, what) => `#live-dock .live-pane[data-session="${key}"] [data-key="${what}"]`;
  // ORCH-2199: every pane header has Full screen, Split right, Split down, Pin, Close and More; under 720 px Split and
  // Pin fold into More (a phone has no split and no pin); More has the place (Where Focus sits) and the rest
  const controls = async () => {
    for (const p of await panes()) {
      const has = async what => !!await page.$(inPane(p.key, what));
      if (!await has('live-pane-more') || !await has('live-close')) throw new Error(`the pane of ${p.key} has no More or close`);
      for (const k of ['live-pin', 'live-split-right', 'live-split-down']) if (phone === await has(k)) throw new Error(`the pane of ${p.key} ${phone ? 'offers' : 'has no'} ${k} on a ${phone ? 'phone' : 'desktop'}`);
      if (await has('live-beside') || await has('live-history')) throw new Error(`the header of ${p.key} still has Add beside or History`);
      const icons = await page.$$eval(`#live-dock .live-pane[data-session="${p.key}"] .live-ctl > .btn`, els => els.filter(b => b.getBoundingClientRect().width > 0).length);
      if (icons > 6) throw new Error(`the header of ${p.key} has ${icons} buttons; it has Full screen, Split right, Split down, Pin, Close and More`);
      await page.click(inPane(p.key, 'live-pane-more'));
      await page.waitForSelector('[data-key="live-more-menu"]', { timeout: 5000 });
      if (!await page.$('[data-key="live-more-menu"] [data-live="place"][data-mode="bottom"]')) throw new Error(`More of ${p.key} has no place`);
      if (!await page.$('[data-key="live-more-menu"] [data-live="place"][data-mode="bar"]')) throw new Error(`More of ${p.key} has no Bar only`);
      if (!phone) for (const k of ['live-pin', 'live-more-split-right', 'live-more-split-down']) if (!await page.$(`[data-key="live-more-menu"] [data-key="${k}"]`)) throw new Error(`More of ${p.key} has no ${k} (it shows when the pane is under 720 px)`);
      await page.keyboard.press('Escape');
      await page.waitForSelector('[data-key="live-more-menu"]', { state: 'detached', timeout: 5000 });
    }
  };
  // ORCH-2200: up to four panes show at once, whatever the room; Split right asks which session (Chat with...): the first one offered
  const addBeside = sel => splitBeside(page, sel);
  const sideBySide = (list, stacked) => list.every((p, i) => !i || (stacked ? p.y > list[i - 1].y && p.x === list[0].x : p.x > list[i - 1].x && p.y === list[0].y));
  await liveBarState(page);
  barAsk = true;  // the waiting tickets carry their open question, as orch's state does
  await page.goto(dash + '/#home');
  await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  await page.reload();
  await mainHasText(page);
  await page.waitForSelector('#live-dock[data-mode="bar"] #live-bar [data-key="live-open"]', { timeout: 10000 });
  await page.click('[data-key="live-open"]');
  await page.waitForSelector('#live-dock:is([data-mode="bottom"], [data-mode="right"]) .live-pane', { timeout: 5000 });
  await toBottom(page);  // this step checks the split at the bottom
  let list = await count(1);
  await controls();
  if (phone) {
    // a phone shows one session at a time: no split; a second session from the bar takes the pane
    if (await page.$('[data-key="live-split-right"], [data-key="live-split-down"]')) throw new Error('a phone offers a split');
    await page.evaluate(() => window.LiveLayer.beside('t_bar232'));
    list = await count(1);
    if (list[0].key !== 't_bar232') throw new Error('on a phone the second session does not take the pane');
  } else {
    // Split right three times: two, three, then four panes next to each other; the fourth is the most
    const last = () => panes().then(l => l[l.length - 1].key);
    // ORCH-5492: Split offers a new Plain terminal only where the bar's New does: with 'Let me type into the plain
    // terminal' off (the default) it has Chat with... and Terminal only; turned on, Plain terminal is there too
    const plainRow = async () => {
      await openSplit(page, inPane(await last(), 'live-split-right'));
      await page.waitForSelector('[data-key="live-split-menu"] [data-key="live-split-term"]', { timeout: 5000 });
      const has = !!(await page.$('[data-key="live-split-menu"] [data-key="live-split-plain"]'));
      await page.keyboard.press('Escape');
      await page.waitForSelector('[data-key="live-split-menu"]', { state: 'detached', timeout: 5000 });
      return has;
    };
    if (await plainRow()) throw new Error('Split offers a Plain terminal while typing into it is turned off');
    barTyping = true;
    await page.reload();  // the page reads the setting from the start
    await mainHasText(page);
    await page.waitForSelector('#live-dock .live-pane', { timeout: 10000 });
    if (!(await plainRow())) throw new Error('Split offers no Plain terminal while typing into it is turned on');
    await addBeside(inPane(await last(), 'live-split-right'));
    list = await count(2);
    if (!sideBySide(list)) throw new Error('two panes do not sit next to each other');
    // every pane title has room: the title of each pane is at least 120 px wide (fd-12-split-1280 cut them to a word)
    const titles = await page.$$eval('#live-dock .live-pane .live-pt', els => els.map(e => Math.round(e.getBoundingClientRect().width)));
    if (titles.some(w => w < 120)) throw new Error('a pane title is cut short: ' + titles.join(', ') + ' px');
    await addBeside(inPane(await last(), 'live-split-right'));
    await addBeside(inPane(await last(), 'live-split-right'));
    list = await count(4);
    if (!sideBySide(list)) throw new Error('the panes do not sit next to each other');
    if (!list[list.length - 1].on || list.filter(p => p.on).length !== 1) throw new Error('the new pane is not the selected one');
    if (!(await page.$('[data-key="live-divider"]'))) throw new Error('the panes have no divider between them');
    // with four panes Split is not greyed; its menu says four is the most and offers no session
    if (await page.$eval(inPane(list[0].key, 'live-split-right'), b => b.disabled)) throw new Error('split is greyed with four panes');
    await openSplit(page, inPane(list[0].key, 'live-split-right'));
    const none = (await page.textContent('[data-key="live-split-menu"] [data-key="live-split-none"]', { timeout: 5000 }).catch(() => '')).trim();
    if (!/^Up to four sessions show at once/.test(none)) throw new Error(`split with four panes does not say why (it says "${none}")`);
    if (await page.$('[data-key="live-split-menu"] [data-key="live-split-pick"]')) throw new Error('split offers a fifth session');
    await page.keyboard.press('Escape');
    await page.waitForSelector('[data-key="live-split-menu"]', { state: 'detached', timeout: 5000 });
    await controls();
    await askCardsInPanes(page);
    // the smallest panes: four in a part of the window, about 200 px each (ORCH-6731)
    await page.$eval('#live-dock .live-panel', el => { el.style.width = '820px'; });
    await askCardsInPanes(page);
    await page.$eval('#live-dock .live-panel', el => { el.style.width = ''; });
  }
  // the split stays while the page changes (the same element, never painted again)
  await page.$eval('[data-key="live-panel"]', el => { el.dataset.kept = '1'; });
  for (const hash of ['#tickets', '#review', '#home']) {
    await page.evaluate(h => { location.hash = h; }, hash);
    await mainHasText(page);
  }
  if (!await page.$('[data-key="live-panel"][data-kept="1"]')) throw new Error('the split did not stay when the page changed');
  if ((await panes()).length !== list.length) throw new Error('the split lost a pane when the page changed');
  // pin one pane
  const one = list[0].key;
  if (phone) await page.evaluate(k => window.LiveSessions.pin(k, true), one);  // a phone pane has no Pin button (ORCH-2199)
  else if (await page.isVisible(inPane(one, 'live-pin'))) await page.click(inPane(one, 'live-pin'));
  else {
    await page.click(inPane(one, 'live-pane-more'));
    await page.click('[data-key="live-more-menu"] [data-key="live-pin"]');
  }
  await page.waitForFunction(k => window.LiveSessions.pins.includes(k), one, { timeout: 5000 });
  if (!await page.evaluate(k => window.LiveLayer.pins.includes(k), one)) throw new Error('the pin was not kept');
  // place from a pane: on the right the panes stack; then back to the bottom (a phone has no right)
  const place = async mode => {
    if (await page.$(inPane(one, 'live-pane-place'))) await page.click(inPane(one, 'live-pane-place'));
    else await page.click(inPane(one, 'live-pane-more'));
    const opt = await page.$(`#live-dock .live-pane .live-pop [data-live="place"][data-mode="${mode}"]`);
    if (!opt || await opt.isDisabled()) return false;  // greyed with its reason on a phone
    await opt.click();
    await page.waitForSelector(`#live-dock[data-mode="${mode}"] .live-panel[data-mode="${mode}"]`, { timeout: 5000 });
    return true;
  };
  if (await place('right') === phone) throw new Error(phone ? 'a phone offers the right edge' : 'the pane has no right place');
  if (!phone) {
    // ORCH-1616: the layer to the side beside a page: the page keeps at least 600 px, so it stays usable
    for (const hash of ['#review', '#tickets']) {
      await page.evaluate(h => { location.hash = h; }, hash);
      await mainHasText(page);
      await motionQuiet(page);
      const room = await page.evaluate(() => {
        const main = document.querySelector('main'), panel = document.querySelector('#live-dock .live-panel');
        return Math.round(Math.min(main.getBoundingClientRect().right, panel.getBoundingClientRect().left) - main.getBoundingClientRect().left);
      });
      if (room < 580) throw new Error(`beside the panel ${hash} gets only ${room} px`);
      // W-004 (owner, 28 Nov, way A; before: ORCH-1616 "reads whole"): beside the panel the top bar never wraps; its page
      // name may shorten with "…" but never goes away, and the page's own heading still says the name in full
      await barIsOneRow(page);
      const name = await page.$eval('#crumb', el => ({w: el.getBoundingClientRect().width, dots: getComputedStyle(el).textOverflow === 'ellipsis', cut: el.scrollWidth > el.clientWidth + 1, text: el.textContent.trim()}));
      if (name.w < 24 || (name.cut && !name.dots)) throw new Error(`beside the panel the page name of ${hash} is cut (${Math.round(name.w)} px${name.dots ? '' : ', no "…"'})`);
      const h1 = await page.$eval('main h1', el => ({text: el.textContent.trim(), cut: el.scrollWidth > el.clientWidth + 1})).catch(() => null);
      if (!h1 || h1.cut || !h1.text.startsWith(name.text)) throw new Error(`beside the panel the heading of ${hash} does not say "${name.text}" in full`);
      await extraShot(page, 'split-side-' + hash.slice(1), width);
    }
    await page.evaluate(() => { location.hash = '#home'; });
    await mainHasText(page);
    await place('bottom');
  } else await page.keyboard.press('Escape');
  // minimise to the bar (More, Bar only); Open brings the split back
  await page.click(inPane(one, 'live-pane-more'));
  await page.click('[data-key="live-more-menu"] [data-live="place"][data-mode="bar"]');
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  await page.click('[data-key="live-open"]');
  list = await count(list.length);
  // close one pane: the others take its room
  if (!phone) {
    const room = list.reduce((a, p) => a + p.w, 0), gone = list[1].key;
    await page.click(inPane(gone, 'live-close'));
    const left = await count(list.length - 1);
    if (left.some(p => p.key === gone)) throw new Error('the closed pane is still there');
    const now = left.reduce((a, p) => a + p.w, 0);
    if (Math.abs(now - room) > 3) throw new Error(`the others did not take the room (${room} px before, ${now} px after)`);
    // the picture: four panes again
    await addBeside(inPane(left[0].key, 'live-split-right'));
    // four sessions are in the layout; a quiet one may sit in the bar while the page has cards to answer (ORCH-261)
    await page.waitForFunction(n => window.LiveLayer.panes.length === n, list.length, { timeout: 5000 });
    await page.waitForFunction(n => document.querySelectorAll('#live-dock .live-pane').length >= n, list.length - 1, { timeout: 5000 });
  } else {
    await page.click(inPane(list[0].key, 'live-close'));
    await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
    await page.click('[data-key="live-open"]');
    await count(1);
  }
  await page.waitForTimeout(300);
  await noSideways(page);
}

// Step 33. Permission mode of a session without a ticket (ORCH-818). Like step 15 the test dashboard has no orch to
// start helpers, so the step answers session.new like the core does (`orch session new <kind> --permission-mode <m>`,
// tested in workspace/tests/test_sessionmode.py) and the next state carries state.session_modes as the server builds
// it (data.load_session_modes). Everything else is the real page: the New menu's Permissions row, the pane's line.
async function permModes(page, dash, width) {
  // FD_SHOTS=<folder>: also pictures of the warning and the pane's line (for the ticket), not only the end
  const extra = async name => process.env.FD_SHOTS && (await page.waitForTimeout(600), page.screenshot({ path: require('node:path').join(process.env.FD_SHOTS, `fd-33-${name}-${width}.png`) }));
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  const id = 't_ntmanag01', calls = [];
  const LABEL = { ask: 'Default', edits: 'Accept edits', auto: 'Auto', full: 'Bypass permissions' };
  const ws = { top: 'full', warned: false, remembered: 'auto', running: null };
  const rank = m => ['ask', 'edits', 'auto', 'full'].indexOf(m);
  const modes = () => Object.fromEntries(['manager', 'empty', 'chat'].map(k => {
    const cur = k === 'manager' && rank(ws.remembered) <= rank(ws.top) ? ws.remembered : ws.top;
    const run = k === 'manager' ? ws.running : null;
    return [k, { current: cur, label: LABEL[cur], full_warned: ws.warned, running: run, running_label: run ? LABEL[run] : null,
      choices: Object.keys(LABEL).map(m => ({ mode: m, label: LABEL[m], allowed: rank(m) <= rank(ws.top) })) }];
  }));
  let last = null;
  const dress = st => {
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    st.settings = { ...(st.settings || {}), focus_preview_on: true };
    st.sessions = ws.running ? [{ id, kind: 'manager', title: 'Manager', open: true }] : [];
    st.runs = { ...(st.runs || {}) };
    if (ws.running) st.runs[id] = { running: true, helper: { state: 'idle' }, claim: { agent: 'agent:claude' } };
    st.session_modes = modes();
    st.rev = 'pm-' + calls.length + '-' + ws.top + '-' + ws.warned;
    last = st;
    return st;
  };
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    route.fulfill({ response: res, json: st.unchanged && last ? dress({ ...last }) : dress(st) });
  });
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, sessions: ws.running ? [{
    id, key: '', title: 'Manager', kind: 'manager', status: 'idle', word: 'Idle', detail: '', waiting_on: [], question: null, lines: [],
    tool: 'Claude Code', model: null, mode: 'live', opened_at: null, open_seconds: null, idle_seconds: null, closes_in_seconds: null,
    last_at: null, pinned: true, name: null }] : [] } }));
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op !== 'session.new') return route.continue();
    calls.push([body.args.kind, body.args.permissions || '']);
    const m = body.args.permissions;
    if (m && rank(m) > rank(ws.top)) return route.fulfill({ status: 422, body: 'Bypass permissions is not allowed in this workspace.' });
    if (m) { ws.remembered = m; if (m === 'full') ws.warned = true; }
    ws.running = m || ws.remembered;
    route.fulfill({ json: dress({ ...last }) });
  });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.waitForSelector('#live-bar [data-lbar-new]', { timeout: 10000 });
  const openMenu = async () => {
    await page.click('#live-bar [data-lbar-new]');
    await page.waitForSelector('#live-bar [data-key="lbar-perm"]', { timeout: 5000 });
  };
  // the New menu has the tool's four modes; nothing picked: the Manager says it starts in its own (Auto)
  await openMenu();
  const segs = await page.$$eval('#live-bar [data-lbar-perm]', els => els.map(el => el.innerText.trim()));
  if (segs.join('|') !== 'Default|Accept edits|Auto|Bypass permissions') throw new Error(`the Permissions row has ${segs.join(', ')}`);
  const mgr = () => page.textContent('#live-bar [data-lbar-kind="manager"]');
  if (!/Auto/.test(await mgr())) throw new Error(`the Manager does not say its mode: ${await mgr()}`);
  // Bypass permissions: one plain warning the first time, the Manager says it starts so
  await page.click('#live-bar [data-lbar-perm="full"]');
  await page.waitForSelector('#live-bar [data-key="lbar-perm-warn"]', { timeout: 3000 });
  await extra('warning');
  if (!/Bypass permissions/.test(await mgr())) throw new Error(`the Manager does not say Bypass permissions: ${await mgr()}`);
  await page.click('#live-bar [data-lbar-kind="manager"]');
  const stat = `#live-dock .live-pane[data-session="${id}"] [data-key="live-status"]`;
  await page.waitForSelector(stat, { timeout: 10000 });
  if (JSON.stringify(calls[0]) !== '["manager","full"]') throw new Error(`the start sent ${JSON.stringify(calls[0])}`);
  // the pane's permissions sit in the status popover (ORCH-2199): the mode in use is marked, a change restarts the helper
  const pick = '#live-dock [data-key="live-status-menu"] [data-key="live-perm-pick"]';
  await page.click(stat);
  await page.waitForSelector(pick, { timeout: 3000 });
  const line = async () => (await page.$eval(pick + ' [aria-pressed="true"]', el => el.textContent)).trim();
  if (await line() !== 'Bypass permissions') throw new Error(`the pane says "${await line()}"`);
  if (!/A change restarts the helper; its conversation stays\./.test(await page.textContent(pick))) throw new Error('the popover does not say a change restarts the helper');
  if (await page.$('#live-dock [data-key="live-perm"], #live-dock [data-key="live-perm-row"]')) throw new Error('the pane still has a permissions row');
  await extra('pane');
  // the pane goes on in another mode (the same conversation): Auto
  await extra('pane-menu');
  await page.click('#live-dock [data-live-perm="auto"]');
  await page.waitForFunction(() => !document.querySelector('#live-dock [data-key="live-status-menu"]'), null, { timeout: 5000 });
  await page.click(stat);
  await page.waitForSelector(pick, { timeout: 3000 });
  await page.waitForFunction(p => document.querySelector(p + ' [aria-pressed="true"]')?.textContent.trim() === 'Auto', pick, { timeout: 5000 });
  if (JSON.stringify(calls[1]) !== '["manager","auto"]') throw new Error(`the restart sent ${JSON.stringify(calls[1])}`);
  // a workspace that does not allow Bypass permissions: the segment is off and says why
  ws.top = 'auto'; ws.warned = false;
  await page.reload();
  await mainHasText(page);
  await minLayer(page);
  await page.waitForSelector('#live-bar [data-lbar-new]', { timeout: 10000 });
  await openMenu();
  const off = await page.$eval('#live-bar [data-lbar-perm="full"]', el => [el.disabled, el.title]);
  if (!off[0] || !/Not allowed in this workspace/.test(off[1])) throw new Error(`Bypass permissions is not off: ${off}`);
  await page.click('#live-bar [data-lbar-perm="edits"]');
  await page.waitForSelector('#live-bar [data-lbar-perm="edits"][aria-pressed="true"]', { timeout: 3000 });
}

// Step 15. Sessions without a ticket (ORCH-364). The test dashboard has no orch to start helpers, so the step answers
// the one start call (session.new) like the server does: the core makes the session (`orch session new <kind>`, tested
// in workspace/tests/test_sessions.py) and the next state lists it in state.sessions, a helper with its run; the live
// sessions API (/api/sessions) lists the open ones with their kind, as sessions.py no_ticket builds them. Everything
// else is the real page: the bar's New menu, the buttons at the top of Focus, the layer, the pins.
const NO_TICKET = [['empty', 'Empty helper', 't_ntempty01'], ['chat', 'Chat helper', 't_ntchat001'],
  ['terminal', 'Plain terminal', 't_ntterm001'], ['manager', 'Manager', 't_ntmanag01']];
async function noTicket(page, dash, width) {
  const phone = width <= 720;
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  const made = [], calls = [];
  let last = null;
  const dress = st => {
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    // the plain terminal is offered only where the owner lets people type into it (ORCH-3738)
    st.settings = { ...(st.settings || {}), terminal_typing_on: true };
    st.sessions = made.map(([kind, title, id]) => ({ id, kind, title, open: true }));
    st.runs = { ...(st.runs || {}) };
    made.forEach(([kind, , id]) => { if (kind !== 'terminal') st.runs[id] = { running: true, helper: { state: kind === 'empty' ? 'working' : 'idle' }, claim: { agent: 'agent:claude' } }; });
    st.rev = 'nt-' + made.length;
    last = st;
    return st;
  };
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    route.fulfill({ response: res, json: st.unchanged && last ? dress({ ...last }) : dress(st) });
  });
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { lines: 8, age_ms: 0, sessions: made.map(([kind, title, id]) => ({
    id, key: '', title, kind, status: kind === 'empty' ? 'working' : 'idle', word: kind === 'empty' ? 'Working' : kind === 'terminal' ? 'Open' : 'Idle',
    detail: '', waiting_on: [], question: null, lines: [], tool: kind === 'terminal' ? null : 'Claude Code', model: null,
    mode: kind === 'terminal' ? null : 'live', opened_at: null, open_seconds: null, idle_seconds: null, closes_in_seconds: null, last_at: null,
    pinned: true, name: null })) } }));  // orch pins a session without a ticket until it is unpinned (ORCH-361)
  // the plain terminal opens the bridge stream (ORCH-743/744); here it answers that the screen is not there
  await page.route(/\/api\/term\/stream(\?.*)?$/, route => route.fulfill({ status: 200, contentType: 'text/event-stream',
    body: 'retry: 600000\n\nevent: hello\ndata: {"typing_allowed": false}\n\nevent: end\ndata: {"state": "none"}\n\n' }));
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op !== 'session.new') return route.continue();
    calls.push(body.args.kind);
    const one = NO_TICKET.find(n => n[0] === body.args.kind);
    if (!one) return route.fulfill({ status: 400, body: 'Choose an empty helper, a chat helper, a plain terminal or the Manager.' });
    if (!made.includes(one)) made.push(one);
    route.fulfill({ json: dress({ ...last }) });
  });
  await page.goto(dash + '/#home');
  await mainHasText(page);
  await page.waitForSelector('#live-bar [data-lbar-new]', { timeout: 10000 });
  const menu = async () => {
    await page.click('#live-bar [data-lbar-new]');
    await page.waitForSelector('#live-bar [data-key="lbar-new-menu"]', { timeout: 5000 });
    return page.$$eval('#live-bar [data-lbar-kind]', els => els.map(el => [el.dataset.lbarKind, el.innerText.replace(/\s+/g, ' ').trim()]));
  };
  // the New menu: four choices with draft D's words; Esc closes it
  const first = await menu();
  const words = first.map(x => x[1]).join(' | ');
  for (const [kind, title] of NO_TICKET) if (!first.some(x => x[0] === kind && x[1].startsWith(title))) throw new Error(`the New menu has no ${title}: ${words}`);
  if (!/A helper with no ticket and no task yet/.test(words) || !/Talk to it about your tickets and helpers/.test(words)) throw new Error(`the New menu does not say what each one does: ${words}`);
  await page.keyboard.press('Escape');
  await page.waitForSelector('#live-bar [data-key="lbar-new-menu"]', { state: 'detached', timeout: 5000 });
  // start each one from the menu: it opens in the layer and is pinned by itself
  for (const [kind, title, id] of NO_TICKET) {
    await menu();
    await page.click(`#live-bar [data-lbar-kind="${kind}"]`);
    await page.waitForSelector(`#live-dock .live-pane[data-session="${id}"]`, { timeout: 10000 });
    const head = await page.textContent(`#live-dock .live-pane[data-session="${id}"] .live-pt`);
    if (head.trim() !== title) throw new Error(`the pane of the ${title} says "${head.trim()}"`);
    const pins = await page.evaluate(() => window.LiveSessions?.pins || []);  // kept by orch for the workspace (ORCH-361)
    if (!pins.includes(id)) throw new Error(`the ${title} is not pinned`);
    const stat = await page.$(`#live-dock .live-pane[data-session="${id}"] [data-key="live-status"]`);  // a plain terminal has no status pill
    if (stat) { await stat.click(); await page.waitForSelector('[data-key="live-status-menu"]', { timeout: 3000 }); }
    if (await page.$(`#live-dock .live-pane[data-session="${id}"] [data-key="live-open-ticket"]`)) throw new Error(`the ${title} offers Open ticket`);
    if (stat) await page.keyboard.press('Escape');
  }
  if (calls.join() !== 'empty,chat,terminal,manager') throw new Error(`the start calls were ${calls.join()}`);
  // the bar's Helpers menu lists them by name (ORCH-2198), on a wide screen and on a phone
  await page.click('#live-bar [data-lbar-list="helpers"]');
  await page.waitForSelector('#live-bar [data-key="lbar-pop"]', { timeout: 5000 });
  const barText = await page.textContent('#live-bar [data-key="lbar-pop"]');
  for (const [, title] of NO_TICKET) if (!barText.includes(title)) throw new Error(`the Helpers menu does not show the ${title}`);
  await page.keyboard.press('Escape');
  // the menu now offers to go to the open ones; a second New starts nothing
  const again = await menu();
  if (!again.every(x => /Already open: go to it/.test(x[1]))) throw new Error(`the New menu does not say they are open: ${again.map(x => x[1]).join(' | ')}`);
  await page.click('#live-bar [data-lbar-kind="manager"]');
  await page.waitForSelector('#live-bar [data-key="lbar-new-menu"]', { state: 'detached', timeout: 5000 });
  if (calls.length !== 4) throw new Error('a second New of the Manager started another one');
  // the same four behind one Start menu at the top of Focus (ORCH-3738), after what needs the person; the open sessions on the page
  await minLayer(page);
  await page.evaluate(() => { location.hash = '#addon/focus'; });
  await page.waitForSelector('[data-key="wall-start"] [data-lbar-new="wall"]', { timeout: 10000 });
  const order = await page.$eval('[data-key="wall-sum"]', el => [...el.children].map(c => c.dataset.key));
  if (order.indexOf('wall-hero') !== 0 || order.indexOf('wall-start') < 1) throw new Error(`the top of Focus is not need-you first: ${order.join(', ')}`);
  await page.click('[data-key="wall-start"] [data-lbar-new="wall"]');
  await page.waitForSelector('[data-key="wall-start-menu"]', { timeout: 5000 });
  const buttons = await page.$$eval('[data-key="wall-start-menu"] [data-lbar-kind]', els => els.map(el => el.innerText.replace(/\s+/g, ' ').trim()));
  // all four are open by now, so each row says it goes to the open one
  if (buttons.length !== 4 || !buttons.every(b => /Already open: go to it/.test(b))) throw new Error(`the Start menu of Focus has ${buttons.join(' | ')}`);
  // the wall shows them in the Pinned band (a session without a ticket is pinned until it is unpinned, ORCH-361)
  for (const [, title, id] of NO_TICKET) {
    if (!await page.$(`[data-band="pin"] [data-tile="${id}"]`)) throw new Error(`the wall does not show the ${title} as pinned`);
  }
  await page.click('[data-key="wall-start-menu"] [data-lbar-kind="chat"]');
  await page.waitForSelector('#live-dock .live-pane[data-session="t_ntchat001"]', { timeout: 10000 });
  if (calls.length !== 4) throw new Error('the Chat helper row on Focus started a second one');
  await menu();  // the picture: Focus with the New menu open, as in draft D
  await noSideways(page);
}

// Step 6: the Focus button on the ticket page and on every ticket row, and Open ticket back from the session. The test
// workspace has one ticket, so the step adds four with the run states the button speaks for.
const FOCUS_TICKETS = [['run', 'ORCH-189', 'New price list for the shop', 'Watch'], ['wait', 'ORCH-190', 'Send the weekly summary', 'Answer'],
  ['idle', 'ORCH-191', 'Tidy the release notes', 'Open'], ['none', 'ORCH-192', 'Opening hours page', 'Start']];
async function focusButton(page, dash, width) {
  const phone = width <= 720;
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  const HELPER = { wait: 'you', run: 'working', idle: 'idle' };
  const id = key => 't_fb' + key.slice(5);
  let answered = null, lastState = null;  // the answer the pane sent; the page's state as last served
  const unasked = st => ({ ...st, tickets: st.tickets.map(t => t.id === id('ORCH-190') ? { ...t, questions: [] } : t) });
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op !== 'answer' || body.args.ticket !== id('ORCH-190') || !lastState) return route.fallback();
    answered = body.args.answer;
    await new Promise(r => setTimeout(r, 300));  // the answer takes a moment, as with orch: the buttons wait disabled
    route.fulfill({ json: unasked(lastState) });  // the server answers an action with the page's state
  });
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    const st = await res.json();
    const base = (st.tickets || []).find(t => t.id !== WIDGET_ID) || {};  // not the demo ticket of every widget kind
    const extra = FOCUS_TICKETS.map(([s, key, title]) => ({ ...base, id: id(key), key, title, status: s === 'none' ? 'ready' : 'active',
      questions: s === 'wait' ? [{ id: 'q1', text: 'Send it to the whole team or only to sales?', options: ['Whole team', 'Only sales'] }] : [],
      checks: [], sessions: [] }));
    st.tickets = [...(st.tickets || []).filter(t => !String(t.id).startsWith('t_fb')), ...extra];
    st.runs = { ...(st.runs || {}) };
    FOCUS_TICKETS.forEach(([s, key]) => { if (s !== 'none') st.runs[id(key)] = { running: true, helper: { state: HELPER[s] }, claim: { agent: 'agent:claude' } }; });
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    st.settings = { ...(st.settings || {}), 
      addons: [...((st.settings || {}).addons || []).filter(a => a.name !== live.name), live] };
    lastState = st;
    route.fulfill({ response: res, json: answered ? unasked(st) : st });
  });
  // the added tickets have no files on disk: their ticket pages get an empty list of results
  await page.route(/\/api\/artifacts\/t_fb/, route => route.fulfill({ json: { files: [] } }));
  // the Start choice of a ticket with no helper lists its earlier sessions (ORCH-362): none for these fake tickets
  await page.route(/\/api\/sessions\/t_fb/, route => route.fulfill({ json: { available: true, sessions: [] } }));
  await page.goto(dash + '/#tickets');
  await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  await page.reload();
  await mainHasText(page);
  // O-13 (owner, 28 Nov, ORCH-2438): a ticket row has no button, it ends in one state mark; the session opens from the
  // ticket page (its first button), and the list stays as it was
  const rowSel = phone ? k => `[data-key="short-${id(k)}"]` : k => `[data-key="tree-${id(k)}"]`;
  for (const [, key] of FOCUS_TICKETS) {
    await page.waitForSelector(rowSel(key), { timeout: 10000 });
    if (await page.$(`${rowSel(key)} [data-key="live-session-btn"]`)) throw new Error(`the row of ${key} still has a Focus button`);
  }
  const stripBtn = key => `[data-key="ticket-strip-${id(key)}"] :is([data-key="live-session-btn"], [data-key="ticket-open-layer"])`;
  const openFromTicket = async key => {
    await page.evaluate(h => { location.hash = h; }, '#ticket/' + id(key));
    await mainHasText(page);
    await tapAbove(page, stripBtn(key));
  };
  // the ticket page's button opens that session in the layer, the page stays
  await openFromTicket('ORCH-191');
  await page.waitForSelector(`#live-dock .live-pane[data-session="${id('ORCH-191')}"]`, { timeout: 5000 });
  if (await page.evaluate(() => location.hash) !== '#ticket/' + id('ORCH-191')) throw new Error('the Focus button left the ticket page');
  if (!await page.evaluate(() => !!document.activeElement?.closest('#live-dock'))) throw new Error('the keyboard did not move into the session');
  // ORCH-709: the waiting question answered with the keyboard in its pane; the keyboard stays in the pane (never by
  // hand here) and Esc steps the layer back to the bar
  await openFromTicket('ORCH-190');
  const waitPane = `#live-dock .live-pane[data-session="${id('ORCH-190')}"]`;
  if (!phone) {
    // ORCH-4701: a question shows once per page: beside its own ticket page the pane points to the card there; on
    // another page the pane asks it
    await page.waitForSelector(`${waitPane} [data-live-ask] [data-key="one-answer-on-card"]`, { timeout: 5000 });
    await page.evaluate(() => { location.hash = '#home'; });
    await mainHasText(page);
  }
  await page.waitForSelector(`${waitPane} [data-live-ask] [data-key="live-ask-option-0"]`, { timeout: 5000 });
  await page.focus(`${waitPane} [data-key="live-ask-option-0"]`);
  await page.keyboard.press('Enter');
  await page.waitForFunction(p => document.querySelector(p + ' [data-live-ask]')?.hidden, waitPane, { timeout: 10000 });
  for (let i = 0; i < 80 && answered === null; i++) await page.waitForTimeout(100);  // sent after the Undo window (ORCH-1359)
  if (answered !== 'Whole team') throw new Error('the answer sent was ' + JSON.stringify(answered));
  await page.waitForTimeout(100);
  const at = await page.evaluate(p => { const a = document.activeElement; return document.querySelector(p)?.contains(a) ? '' : (a?.tagName || 'nothing'); }, waitPane);
  if (at) throw new Error('after the answer the keyboard is on ' + at + ', not in the pane');
  await page.keyboard.press('Escape');
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 }).catch(() => { throw new Error('Esc after the answer did not step the layer back'); });
  // the ticket page: "Watch in Focus" opens its session; Open ticket comes back to the same page
  await page.evaluate(h => { location.hash = h; }, '#ticket/' + id('ORCH-189'));
  await mainHasText(page);
  const strip = `[data-key="ticket-strip-${id('ORCH-189')}"] [data-key="live-session-btn"]`;
  await page.waitForSelector(strip, { timeout: 10000 });
  if ((await page.textContent(strip)).trim() !== 'Watch in Focus') throw new Error('the ticket page does not say Watch in Focus');
  if (await page.$('[data-key="watch-live"]')) throw new Error('the old Watch live still shows');
  await page.click(strip);
  const pane = `#live-dock .live-pane[data-session="${id('ORCH-189')}"]`;
  await page.waitForSelector(pane, { timeout: 5000 });
  if (!await page.$eval(`${pane} .key`, el => el.textContent.trim() === 'ORCH-189')) throw new Error('the pane does not show the ticket key');
  // from full screen too: Open ticket steps out of it so the ticket page shows
  // Full screen is a button in every pane header (ORCH-2199); a phone pane has it under More, Where Focus sits
  await fullScreen(page, pane);
  await page.waitForSelector('#live-dock[data-mode="full"]', { timeout: 5000 });
  await page.evaluate(() => { location.hash = '#home'; });
  await mainHasText(page);
  await page.click(`${pane} [data-key="live-status"]`);  // Open ticket is in the status popover
  await page.click(`${pane} [data-key="live-open-ticket"]`);
  await page.waitForFunction(h => location.hash === h, '#ticket/' + id('ORCH-189'), { timeout: 10000 });
  await page.waitForSelector(`[data-key="ticket-strip-${id('ORCH-189')}"]`, { timeout: 10000 });
  if (await page.$('#live-dock[data-mode="full"]')) throw new Error('Open ticket left the ticket page hidden behind full screen');
  // ORCH-676: the layer steps down to the bar so the ticket page is usable; the session stays and Open brings it back
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  if (!await page.evaluate(k => window.LiveLayer.panes.includes(k), id('ORCH-189'))) throw new Error('the session closed when Open ticket was pressed');
  await page.click('[data-key="live-open"]');
  await page.waitForSelector(pane, { timeout: 5000 });
  // More no longer has Open ticket: it is only in the status popover
  if (await page.$(`${pane} [data-key="live-pane-more"]`)) {
    await page.click(`${pane} [data-key="live-pane-more"]`);
    await page.waitForSelector('[data-key="live-more-menu"]', { timeout: 5000 });
    if (await page.$('[data-key="live-more-menu"] [data-key="live-more-ticket"]')) throw new Error('More still has Open ticket');
    await page.keyboard.press('Escape');
  }
  // a ticket with no helper: one start button in the header (ORCH-1466); "Open in Focus" in the ⋯ menu opens its pane,
  // where the start is offered
  await page.evaluate(h => { location.hash = h; }, '#ticket/' + id('ORCH-192'));
  await mainHasText(page);
  const head = `[data-key="ticket-strip-${id('ORCH-192')}"]`;
  await page.waitForSelector(`${head} [data-key="ticket-menu-${id('ORCH-192')}"] > summary`, { timeout: 10000 });
  if (await page.$(`${head} [data-key="live-session-btn"]`)) throw new Error('a ticket with no helper still shows a second start (Start in Focus) beside Start helper');
  await page.click(`${head} [data-key="ticket-menu-${id('ORCH-192')}"] > summary`);
  const start = `${head} [data-key="ticket-open-layer"]`;
  await page.waitForSelector(start, { timeout: 5000 });
  if ((await page.textContent(start)).trim() !== 'Open in Focus') throw new Error('the ⋯ menu of a ticket with no helper has no Open in Focus');
  // Open in Focus is in the bar, not in the menu: on a phone Pin (ORCH-6227) puts Actions on a second row and its open
  // menu lies over the bar, so the menu is closed first, as a person does
  await page.keyboard.press('Escape');
  await page.waitForSelector(`${head} [data-key="ticket-menu-${id('ORCH-192')}"]:not([open])`, { timeout: 5000 });
  await page.click(start);
  await page.waitForSelector(`#live-dock .live-pane[data-session="${id('ORCH-192')}"]`, { timeout: 5000 });
  // the picture: the working ticket's page with its session open, as in draft D
  await page.evaluate(h => { location.hash = h; }, '#ticket/' + id('ORCH-189'));
  await mainHasText(page);
  await page.click(strip);
  await page.waitForSelector(pane, { timeout: 5000 });
  await page.waitForTimeout(300);
  await noSideways(page);
}

// Steps 4, 5, 8 and 11: the wall (ORCH-360) with draft D's 24 sessions of step 9 (liveBarState). Each step starts with
// nothing kept in this browser (folded bands, the layer's place) but keeps what it chose itself across its reload.
async function wallPage(page, dash, tag, sessions, opts = {}) {
  await liveBarState(page);
  barAsk = !!opts.ask;
  if (sessions) await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { sessions: sessions(), lines: 8, age_ms: 0 } }));
  await page.addInitScript(t => { try { if (sessionStorage.getItem('wall') !== t) { localStorage.removeItem('orch.live.wall'); Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); sessionStorage.setItem('wall', t); } } catch (e) { /* none */ } }, tag);
  await page.goto(dash + '/#addon/focus');
  await page.waitForSelector('[data-key="live-wall"] .wall-band', { timeout: 15000 });
}
const tileOf = id => `[data-key="live-wall"] [data-tile="${id}"]`;
async function wallBands(page) {
  return page.$$eval('[data-key="live-wall"] .wall-band', els => els.map(el => el.dataset.band));
}

// Step 4: bands in draft D's order, one summary line, one sentence per tile, and a working tile's peek adds its newest
// line by itself (the sessions API answers with one more line each time).
async function wall(page, dash) {
  let tick = 0;
  await wallPage(page, dash, 'fd4', () => {
    const list = barSessions();
    tick += 1;
    const s = list.find(x => x.id === 't_bar232');
    s.lines = [...s.lines, '⏺ Checked part ' + tick];
    return list;
  });
  const order = await wallBands(page);
  if (order.join(',') !== 'pin,need,queue,idle') throw new Error('the bands are ' + order.join(', ') + ', not Pinned, Needs you and working, In line, Idle');
  const hero = await page.textContent('[data-key="wall-hero"]');
  // ORCH-1358: the wall never says less than Home's number, which also counts what needs the person outside these
  // sessions: the test workspace's own open questions and results (the core's count, ORCH-476) come on top of the 3.
  const own = await page.evaluate(() => fetch('/api/state').then(r => r.json())
    .then(s => (s.counts?.needs_you?.items || []).filter(i => !String(i.ticket).startsWith('t_bar')).length));
  for (const w of [(3 + own) + ' need you', '4 working', '9 in line', '8 idle']) if (!hero.includes(w)) throw new Error(`the summary line misses "${w}": ${hero}`);
  const total = (await page.textContent('[data-key="wall-total"]')).trim();
  // ORCH-1695: plain words; without a limit the counts above say it, the line is the sessions only
  if (!/^24 helpers( · \d+ of \d+ helpers? working)?$/.test(total)) throw new Error('the summary does not say 24 helpers and the helpers working: ' + total);
  const empty = await page.$$eval('[data-key="live-wall"] .wall-tile [data-wall-now]', els => els.filter(el => !el.textContent.trim()).length);
  if (empty) throw new Error(`${empty} tiles say nothing about what their helper does`);
  if (/\bt_[A-Za-z0-9]{3,}/.test(await page.textContent('[data-key="live-wall"]'))) throw new Error('the wall shows a raw ticket id');
  const peek = `${tileOf('t_bar232')} [data-wall-peek]`;
  const first = Number((/Checked part (\d+)/.exec(await page.textContent(peek)) || [])[1]);
  await page.waitForFunction(([sel, n]) => { const m = /Checked part (\d+)/.exec(document.querySelector(sel)?.textContent || ''); return m && Number(m[1]) > n; }, [peek, first], { timeout: 10000 });
  await noSideways(page);
}

// Step 5: the three sessions that wait for an answer are orange tiles first after the pinned band, their sentence is the
// question, nothing on the wall answers; once answered (the API says working) the tile turns back to Working.
async function needsYou(page, dash) {
  let answered = false;
  await wallPage(page, dash, 'fd5', () => barSessions().map(s => answered && s.id === 't_bar238'
    ? { ...s, status: 'working', word: 'Working', detail: 'Keeps the old file name', question: null } : s), { ask: true });
  const need = await page.$$eval('[data-band="need"] .wall-tile', els => els.map(el => [el.dataset.tile, el.dataset.s]));
  if (need.slice(0, 3).some(([, s]) => s !== 'needs-you') || need.slice(3).some(([, s]) => s === 'needs-you')) throw new Error('the needs-you tiles are not first: ' + need.map(x => x.join(' ')).join(', '));
  const [orange, plain, want] = await page.evaluate(([a, b]) => {
    const c = el => getComputedStyle(el).borderTopColor, t = document.createElement('span');
    t.style.color = 'var(--needs-you)'; document.body.append(t);
    const goal = getComputedStyle(t).color; t.remove();
    return [c(document.querySelector(a)), c(document.querySelector(b)), goal];
  }, [tileOf('t_bar238'), tileOf('t_bar232')]);
  if (orange !== want || orange === plain) throw new Error(`the needs-you tile is not orange (${orange}, working ${plain}, orange ${want})`);
  if (!/Keep the old file name/.test(await page.textContent(`${tileOf('t_bar238')} [data-wall-now]`))) throw new Error('the orange tile does not say the question');
  if (await page.$(`${tileOf('t_bar238')} :is(input, textarea, select, [data-answer], .question-card)`)) throw new Error('the wall itself offers an answer');
  // ORCH-675 (checked since ORCH-701): the layer shows the question with one button per option and a field for an own
  // answer; a click on an option is the answer (the act is caught before orch), then the question leaves the pane
  const asked = [];
  await page.route('**/api/act', async route => {
    const body = route.request().postDataJSON();
    if (body.op !== 'answer') return route.fallback();
    asked.push(body.args);
    barAnswered.add(body.args.ticket);
    // orch answers an action with the new state: the question now has its answer
    const st = { ...barState, tickets: (barState.tickets || []).map(t => t.id !== body.args.ticket ? t
      : { ...t, questions: (t.questions || []).map(q => q.id === body.args.question ? { ...q, answer: body.args.answer } : q) }) };
    route.fulfill({ json: st });
  });
  await page.click(`${tileOf('t_bar238')} [data-wall-open]`);
  await page.waitForSelector('#live-dock .live-pane[data-session="t_bar238"]', { timeout: 5000 });
  const ask = '#live-dock .live-pane[data-session="t_bar238"] [data-live-ask]';
  await page.waitForSelector(`${ask}:not([hidden]) [data-key="live-ask-option-0"]`, { timeout: 10000 })
    .catch(() => { throw new Error('the layer does not offer the options of the waiting question'); });
  const box = await page.$eval(ask, el => ({ q: el.querySelector('.live-ask-q')?.textContent || '',
    opts: [...el.querySelectorAll('[data-key^="live-ask-option-"]')].map(b => b.textContent),
    own: !!el.querySelector('[data-key="live-ask-text"]'), send: !!el.querySelector('[data-key="live-ask-send"]') }));
  if (!/Keep the old file name/.test(box.q)) throw new Error('the layer does not say the question: ' + box.q);
  if (box.opts.join('|') !== BAR_QUESTION.options.join('|')) throw new Error('the layer shows the options ' + box.opts.join(', '));
  if (!box.own || !box.send) throw new Error('the layer has no field and Send for an own answer');
  await page.click(`${ask} [data-key="live-ask-option-0"]`);
  for (let i = 0; i < 80 && !asked.length; i++) await page.waitForTimeout(100);  // sent after the Undo window (ORCH-1359)
  if (asked.length !== 1 || asked[0].ticket !== 't_bar238' || asked[0].question !== 'q1' || asked[0].answer !== BAR_QUESTION.options[0]) {
    throw new Error('the option did not answer the question: ' + JSON.stringify(asked));
  }
  await page.waitForSelector(`${ask}[hidden]`, { state: 'attached', timeout: 10000 })
    .catch(() => { throw new Error('the answered question stayed in the layer'); });
  // the answer redraws the question box and the keyboard falls back to the page (ORCH-709); until that is fixed the
  // step puts it back into the pane, so the Esc below still has the layer to close
  await page.focus('#live-dock .live-pane[data-session="t_bar238"]');
  answered = true;
  await page.evaluate(() => window.LiveSessions.refresh());
  await page.waitForFunction(sel => document.querySelector(sel)?.dataset.s === 'working', tileOf('t_bar238'), { timeout: 10000 });
  // the picture: the wall with its orange tiles, the layer at the bar
  answered = false;
  await page.keyboard.press('Escape');
  await page.evaluate(() => window.LiveSessions.refresh());
  await page.waitForFunction(sel => document.querySelector(sel)?.dataset.s === 'needs-you', tileOf('t_bar238'), { timeout: 10000 });
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  await noSideways(page);
}

// Step 7: pin a working session from its tile: it moves to the Pinned band and the bar shows it with the pinned ones.
// Open it, click its name in the pane header, type a new one and press Enter: the tile, the pane and the bar say the new
// name. The server keeps both (session.pin / session.name): they stay after a reload. Unpin moves the tile back.
async function pinName(page, dash, width) {
  const phone = width <= 720, id = 't_bar232', NAME = 'Usage counts for the owner';
  await wallPage(page, dash, 'fd7');
  const band = async () => page.$eval(tileOf(id), el => el.closest('.wall-band')?.dataset.band);
  if (await band() !== 'need') throw new Error('the working session does not start in Needs you and working');
  await page.click(`${tileOf(id)} [data-wall-pin]`);
  await page.waitForSelector(`[data-band="pin"] [data-tile="${id}"]`, { timeout: 5000 });
  // the page is drawn again when the server answers; the keyboard is back on the pin button within a frame
  await page.waitForFunction(i => document.activeElement?.dataset.wallPin === i, id, { timeout: 2000 }).catch(() => { throw new Error('pinning moved the keyboard place'); });
  if (await page.getAttribute(`${tileOf(id)} [data-wall-pin]`, 'aria-pressed') !== 'true') throw new Error('the pin button does not say pinned');
  // the bar: its row in the Helpers menu (ORCH-2198), the text of that row or null
  const barRow = async () => {
    await page.click('#live-bar [data-lbar-list="helpers"]');
    const el = await page.waitForSelector(`#live-bar [data-lbar-open="${id}"]`, { timeout: 5000 }).catch(() => null);
    const text = el ? (await el.textContent()).trim() : null;
    await page.keyboard.press('Escape');
    return text;
  };
  if ((await barRow()) === null) throw new Error('the bar\'s Helpers menu does not show the pinned session');
  // the name: in the pane header of the open session (draft D: click the name, type, Enter)
  await page.click(`${tileOf(id)} [data-wall-open]`);
  const pane = `#live-dock .live-pane[data-session="${id}"]`;
  await page.click(`${pane} [data-key="live-rename"]`);
  const input = `${pane} [data-key="live-ren-input"]`;
  await page.waitForSelector(input, { timeout: 5000 });
  if (!(await page.evaluate(sel => document.activeElement === document.querySelector(sel), input))) throw new Error('the name field does not have the keyboard');
  await page.fill(input, NAME);
  await page.press(input, 'Enter');
  await page.waitForFunction(([sel, n]) => document.querySelector(sel)?.textContent === n, [`${pane} [data-key="live-rename"]`, NAME], { timeout: 5000 }).catch(() => { throw new Error('the pane does not show the new name'); });
  await page.waitForFunction(sel => document.activeElement === document.querySelector(sel), `${pane} [data-key="live-rename"]`, { timeout: 2000 })
    .catch(() => { throw new Error('after saving the keyboard is not back on the name'); });
  const shown = async () => ({
    tile: (await page.textContent(`${tileOf(id)} .wall-tt`)).trim(),
    pane: await page.$(`${pane} [data-key="live-rename"]`) ? (await page.textContent(`${pane} [data-key="live-rename"]`)).trim() : '',
    chip: await barRow(),
  });
  const check = async when => {
    const got = await shown();
    if (got.tile !== NAME) throw new Error(`${when}: the tile says "${got.tile}"`);
    if (got.pane !== NAME) throw new Error(`${when}: the pane says "${got.pane}"`);
    if (got.chip === null) throw new Error(`${when}: the bar's Helpers menu shows no row for the pinned session`);
    if (!got.chip.includes(NAME)) throw new Error(`${when}: its row in the Helpers menu says "${got.chip}"`);
    if (await band() !== 'pin') throw new Error(`${when}: the session is not in the Pinned band`);
  };
  await check('after saving');
  // kept by the server: a reload (the same page, the layer as it was) shows both
  await page.reload();
  await page.waitForSelector(`[data-band="pin"] [data-tile="${id}"]`, { timeout: 15000 }).catch(() => { throw new Error('after a reload the session is not pinned'); });
  // a reload never opens full screen (step 10): open the session again from its tile
  if (!(await page.$(`${pane} [data-key="live-rename"]`))) await page.click(`${tileOf(id)} [data-wall-open]`);
  await page.waitForSelector(`${pane} [data-key="live-rename"]`, { timeout: 10000 }).catch(() => { throw new Error('after a reload the pane does not open'); });
  await check('after a reload');
  // unpin moves it back; the name stays
  await page.keyboard.press('Escape');
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 }).catch(() => {});
  await page.click(`${tileOf(id)} [data-wall-pin]`);
  await page.waitForFunction(sel => document.querySelector(sel)?.closest('.wall-band')?.dataset.band === 'need', tileOf(id), { timeout: 5000 }).catch(() => { throw new Error('unpin did not move the tile back'); });
  if ((await page.textContent(`${tileOf(id)} .wall-tt`)).trim() !== NAME) throw new Error('unpinning lost the name');
  // pinned again for the picture: the Pinned band with the new name
  await page.click(`${tileOf(id)} [data-wall-pin]`);
  await page.waitForSelector(`[data-band="pin"] [data-tile="${id}"]`, { timeout: 5000 });
  await noSideways(page);
}

// Step 8: 24 sessions: the long bands scroll inside themselves, the filter keeps only matching tiles, a folded band
// stays folded after a reload, and counts read right.
async function manySessions(page, dash, width) {
  await wallPage(page, dash, 'fd8');
  if (!(await page.$('[data-key="wall-bands"][data-many]'))) throw new Error('24 sessions do not count as many');
  if (width > 720) {
    const scrolls = await page.$eval('[data-band="queue"] .wall-lines', el => getComputedStyle(el).overflowY);
    if (scrolls !== 'auto') throw new Error('the long In line band does not scroll inside itself');
    // ORCH-1664: the working tiles use the page's height (a 360 px box showed 2 tiles of 26); the page scrolls
    const tiles = await page.$eval('[data-band="need"] .wall-tiles', el => getComputedStyle(el).overflowY);
    if (tiles === 'auto' || tiles === 'scroll') throw new Error('the working tiles sit in a small box that scrolls inside itself');
  }
  // the sessions only: a ticket that needs you without a session also has a tile (ORCH-1687), marked data-wall-extra
  await page.fill('[data-wall-filter]', 'logo');
  await page.waitForFunction(() => document.querySelectorAll('[data-key="live-wall"] [data-tile]:not([data-wall-extra])').length === 1, null, { timeout: 5000 });
  const head = await page.textContent('[data-band="queue"] .wall-bt');
  if (!/In line \(1\)/.test(head)) throw new Error(`the In line band says "${head.trim()}" for one match`);
  if (!(await page.textContent('[data-key="wall-total"]')).trim().startsWith('24 helpers')) throw new Error('the filter changed the total');
  await page.fill('[data-wall-filter]', 'nothing like this');
  await page.waitForSelector('[data-key="wall-nomatch"]', { timeout: 5000 });
  await page.fill('[data-wall-filter]', '');
  await page.waitForFunction(() => document.querySelectorAll('[data-key="live-wall"] [data-tile]:not([data-wall-extra])').length === 24, null, { timeout: 5000 });
  await page.click('[data-wall-fold="queue"]');
  await page.waitForSelector('[data-wall-fold="queue"][aria-expanded="false"]', { timeout: 5000 });
  if (await page.$('[data-band="queue"] [data-tile]')) throw new Error('the folded band still shows its sessions');
  if (!(await page.evaluate(() => document.activeElement?.dataset.wallFold === 'queue'))) throw new Error('folding moved the keyboard place');
  await page.reload();
  await page.waitForSelector('[data-key="live-wall"] .wall-band', { timeout: 15000 });
  if (!(await page.$('[data-wall-fold="queue"][aria-expanded="false"]'))) throw new Error('the folded band opened again after a reload');
  const tall = await page.evaluate(() => document.documentElement.scrollHeight > innerHeight);
  if (!tall) throw new Error('24 sessions fit without scrolling: the wall does not show them');
  await noSideways(page);
}

// Step 11: a tile zooms into the layer; full screen; Esc goes back one step: full screen, then the panel, then the wall.
async function zoom(page, dash, width) {
  const phone = width <= 720;
  await wallPage(page, dash, 'fd11');
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 10000 });
  await page.click(`${tileOf('t_bar232')} [data-wall-open]`);
  const pane = '.live-pane[data-session="t_bar232"]';
  await page.waitForSelector(`#live-dock:is([data-mode="bottom"], [data-mode="right"]) ${pane}`, { timeout: 5000 });
  if (!(await page.evaluate(p => document.querySelector(p).contains(document.activeElement), pane))) throw new Error('the keyboard did not move into the zoomed session');
  const docked = await page.$eval('#live-dock', el => el.dataset.mode);
  if (phone && docked !== 'bottom') throw new Error('a phone opened the session on the right');
  // a compact pane (narrower than 1200 px, a phone) keeps Full screen in More (ORCH-463)
  await fullScreen(page, pane);
  await page.waitForSelector(`#live-dock[data-mode="full"] ${pane}`, { timeout: 5000 });
  if (!(await page.isVisible('#live-dock[data-mode="full"] #live-bar'))) throw new Error('full screen keeps no strip of the other sessions');
  await page.keyboard.press('Escape');
  await page.waitForSelector(`#live-dock[data-mode="${docked}"] ${pane}`, { timeout: 5000 });
  await page.focus(`${pane} :is([data-key="live-full"], [data-key="live-pane-more"])`);
  await page.keyboard.press('Escape');
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  if (!(await page.isVisible(tileOf('t_bar232')))) throw new Error('the wall is not back after Esc');
  // the picture: the zoomed session in full screen, as in draft D
  await page.click(`${tileOf('t_bar232')} [data-wall-open]`);
  await page.waitForSelector('#live-dock ' + pane, { timeout: 5000 });
  // a compact pane (narrower than 1200 px, a phone) keeps Full screen in More (ORCH-463)
  await fullScreen(page, pane);
  await page.waitForSelector(`#live-dock[data-mode="full"] ${pane}`, { timeout: 5000 });
  await page.waitForTimeout(300);
  await noSideways(page);
}

// Step 28 (ORCH-345): an epic with its helpers, as one group. The state gets the epic "Autumn newsletter" and its four
// sub-tickets (parent chain), the live sessions API answers with their sessions and the group (sessions.py `groups`):
// the main helper and "Write the texts" work (two small helpers inside), "Build the mail page" needs you, "Check the
// links" is in line, "Send a test to the team" has no session yet. One other session works outside the group.
const GROUP = [
  ['ORCH-300', 'Autumn newsletter', 'working', 0], ['ORCH-301', 'Write the texts', 'working', 1],
  ['ORCH-302', 'Build the mail page', 'needs-you', 1], ['ORCH-303', 'Send a test to the team', 'closed', 1],
  ['ORCH-304', 'Check the links', 'in-line', 1], ['ORCH-12', 'Tidy the release notes', 'working', -1],
];
const GWORD = { working: 'Working', 'needs-you': 'Needs you', 'in-line': 'In line', closed: 'No session' };
const GRANK = { 'needs-you': 0, working: 1, 'in-line': 2 };
const gid = key => 't_grp' + key.slice(5);
const SMALL = [{ what: 'Draft intro', seconds: 180 }, { what: 'Draft offers', seconds: 60 }];
async function groupState(page, tweak = null) {
  const live = { name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
    description: 'A live page for one ticket.', page: { path: '/', label: 'Open Focus', live_session: true },
    dashboard: { label: 'Focus', icon: 'target', order: 20 } };
  const HELPER = { working: 'working', 'needs-you': 'you' };
  await page.addInitScript(() => {
    try {
      if (sessionStorage.getItem('grp') !== '1') {
        localStorage.setItem('orch.live.layer', '{}');
        localStorage.setItem('orch.live.pins', '[]');
        sessionStorage.setItem('grp', '1');
      }
    } catch (e) { /* none */ }
  });
  // the dashboard's own state with the group's tickets and runs on top (also the answer to a send: the page takes it whole)
  const shape = st => {
    const base = (st.tickets || []).find(t => t.id !== WIDGET_ID) || {};  // not the demo ticket of every widget kind
    const extra = GROUP.map(([key, title, , depth]) => ({ ...base, id: gid(key), key, title, status: 'active', questions: [], checks: [],
      sessions: [], parent: depth === 1 ? gid('ORCH-300') : null }));
    if (tweak) tweak(extra);
    st.tickets = [...(st.tickets || []).filter(t => !String(t.id).startsWith('t_grp')), ...extra];
    st.runs = { ...(st.runs || {}) };
    GROUP.forEach(([key, , s]) => {
      if (s === 'in-line') st.runs[gid(key)] = { running: false, hold: 'Waits for a free place' };
      else if (s !== 'closed') st.runs[gid(key)] = { running: true, helper: { state: HELPER[s] }, claim: { agent: 'agent:claude' } };
    });
    st.addons = [...(st.addons || []).filter(a => a.name !== live.name), live];
    st.settings = { ...(st.settings || {}), 
      addons: [...((st.settings || {}).addons || []).filter(a => a.name !== live.name), live] };
    return st;
  };
  await page.route(/\/api\/state(\?.*)?$/, async route => {
    const res = await route.fetch();
    if (res.status() !== 200) return route.fulfill({ response: res });
    route.fulfill({ response: res, json: shape(await res.json()) });
  });
  const sessions = GROUP.filter(([, , s]) => s !== 'closed').map(([key, title, s]) => ({ id: gid(key), key, title, status: s, word: GWORD[s],
    detail: s === 'working' ? 'Writing the offers section' : '', waiting_on: [], question: s === 'needs-you' ? 'Which header picture for the mail page?' : null,
    lines: s === 'working' ? ['⏺ ' + title + ': step 2 of 4'] : [], tool: s === 'in-line' ? null : 'Claude Code', model: 'Opus', mode: s === 'in-line' ? null : 'live',
    opened_at: null, open_seconds: s === 'in-line' ? null : 1500, idle_seconds: null, closes_in_seconds: null, last_at: null, kind: '',
    parent: key === 'ORCH-300' || key === 'ORCH-12' ? null : gid('ORCH-300'), small: key === 'ORCH-301' ? SMALL : [] }))
    .sort((a, b) => GRANK[a.status] - GRANK[b.status]);
  const group = { id: gid('ORCH-300'), key: 'ORCH-300', title: 'Autumn newsletter', kind: 'epic',
    members: GROUP.filter(([, , , d]) => d >= 0).map(([key, title, s, depth]) => ({ id: gid(key), key, title, depth, main: depth === 0,
      status: s, word: GWORD[s], small: key === 'ORCH-301' ? SMALL : [] })) };
  await page.route(/\/api\/sessions(\?.*)?$/, route => route.fulfill({ json: { sessions, groups: [group], lines: 8, age_ms: 0 } }));
  await page.route(/\/api\/act$/, async route => {
    const r = await route.fetch({ url: new URL('/api/state', route.request().url()).href, method: 'GET' });
    await route.fulfill({ json: shape(await r.json()) });
  });
}
// The epic is one orange tile; a click opens the helper that needs you with the group beside it; a click on a row swaps
// the session in that pane and the message box names who receives it; small helpers are watch only.
async function groups(page, dash, width) {
  await groupState(page);
  await page.goto(dash + '/#addon/focus');
  const tile = `[data-key="live-wall"] [data-tile="${gid('ORCH-300')}"]`;
  await page.waitForSelector(tile, { timeout: 15000 });
  const t = await page.textContent(tile);
  for (const w of ['Autumn newsletter', '3 helpers', '2 small helpers', '1 needs you', 'Build the mail page']) if (!t.includes(w)) throw new Error(`the group tile misses "${w}": ${t}`);
  if (await page.getAttribute(tile, 'data-s') !== 'needs-you') throw new Error('one helper needs you, but the group tile is not orange');
  for (const k of ['ORCH-301', 'ORCH-302', 'ORCH-304']) if (await page.$(`[data-key="live-wall"] [data-tile="${gid(k)}"]`)) throw new Error(`${k} has its own tile beside its group`);
  await tapAbove(page, `${tile} [data-wall-open]`);
  const pane = `#live-dock .live-pane[data-session="${gid('ORCH-302')}"]`;
  await page.waitForSelector(`${pane} [data-key="live-group"]`, { timeout: 10000 });
  const rows = await page.textContent(`${pane} [data-key="live-group"]`);
  for (const w of ['Main helper', 'Write the texts', 'Draft intro', 'Small helper', 'watch only', 'Send a test to the team', 'Check the links', 'Earlier sessions']) if (!rows.includes(w)) throw new Error(`the switcher misses "${w}"`);
  await page.click(`${pane} [data-key="live-group-${gid('ORCH-301')}"]`);
  const next = `#live-dock .live-pane[data-session="${gid('ORCH-301')}"]`;
  await page.waitForSelector(`${next} [data-key="live-msg-to"]`, { timeout: 10000 });
  const to = (await page.textContent(`${next} [data-key="live-msg-to"]`)).trim();
  if (to !== 'Message to: Write the texts (ORCH-301). Only this helper gets it.') throw new Error('the message box says: ' + to);
  if (await page.getAttribute(`${next} [data-key="live-group-${gid('ORCH-301')}"]`, 'aria-current') !== 'true') throw new Error('the shown helper is not marked in the switcher');
  if ((await page.$$('#live-dock .live-pane')).length !== 1) throw new Error('the swap opened a second pane');
  await page.fill(`${next} [data-live-msg-text]`, 'Use the short intro.');
  const sent = page.waitForRequest(r => r.url().endsWith('/api/act') && r.method() === 'POST' && (r.postData() || '').includes('run.send'));
  await page.click(`${next} [data-key="live-msg-send"]`);
  const body = (await sent).postData() || '';
  if (!body.includes(gid('ORCH-301')) || !body.includes('Use the short intro.')) throw new Error('the message did not go to Write the texts: ' + body.slice(0, 200));
  await page.click(`${next} [data-key="live-group-${gid('ORCH-300')}"]`);
  const main = `#live-dock .live-pane[data-session="${gid('ORCH-300')}"] [data-key="live-msg-to"]`;
  await page.waitForSelector(main, { timeout: 10000 });
  if (!(await page.textContent(main)).includes('the main helper')) throw new Error('the main helper is not named in its message box');
  if (width <= 720 && await page.getAttribute('#live-dock [data-key="live-group"]', 'data-mode') !== 'strip') throw new Error('on a phone the switcher is not a strip');
  if (width <= 720) {  // issue #2597: the strip shows each helper's whole name (two lines at most) on a 44 px chip
    const chips = await page.$$eval('#live-dock [data-key="live-group"] .gtree-row', rows => rows.map(r => { const t = r.querySelector('.gtree-t'); return { name: t.textContent, cut: t.scrollHeight > t.clientHeight + 1 || t.scrollWidth > t.clientWidth + 1, high: r.getBoundingClientRect().height }; }));
    for (const c of chips) if (c.cut || c.high < 43.5) throw new Error(`the strip chip "${c.name}" is cut or under 44 px: ${JSON.stringify(c)}`);
  }
  await noSideways(page);
}

// Step 35 (ORCH-1600, owner): more room for the terminal in full screen. The helper list on the left and Results on the
// right fold to a narrow strip and open again, remembered after a reload; in the Terminal view the waiting question sits
// at the top of the Results column instead of above the screen, and goes back above it while Results is folded.
async function foldView(page, dash, width) {
  await groupState(page, extra => {
    const t = extra.find(x => x.key === 'ORCH-302');
    t.questions = [{ id: 'q1', text: 'Which header picture for the mail page?', options: ['The autumn leaves', 'The shop window'], answer: null }];
  });
  await fakeTermStream(page, false, 200);  // typing is off in this workspace: the terminal offers the way to the switch; the helper is 200 wide
  await page.addInitScript(() => { try { if (sessionStorage.getItem('fold') !== '1') { localStorage.removeItem('orch.live.fold'); localStorage.removeItem('orch.live.view'); sessionStorage.setItem('fold', '1'); } } catch (e) { /* none */ } });
  await page.goto(dash + '/#addon/focus');
  const tile = `[data-key="live-wall"] [data-tile="${gid('ORCH-300')}"]`;
  await page.waitForSelector(tile, { timeout: 15000 });
  await tapAbove(page, `${tile} [data-wall-open]`);
  const pane = `#live-dock .live-pane[data-session="${gid('ORCH-302')}"]`;
  await page.waitForSelector(`${pane} [data-live-ask]:not([hidden])`, { timeout: 10000 });
  if (width <= 720) {  // a phone: the list is a strip and Results a row on top; there is nothing to fold
    if (await page.isVisible(`${pane} .live-fold`)) throw new Error('a fold button shows on a phone');
    await noSideways(page);
    return;
  }
  await fullScreen(page, pane);
  await page.waitForSelector(`#live-dock[data-mode="full"] .live-pane[data-session="${gid('ORCH-302')}"] .live-shelf`, { timeout: 5000 });
  await page.waitForTimeout(600);  // the pane grows into full screen first (motion); a click during it hits the leaving picture
  await page.click(`${pane} [data-key="live-view-term"]`);
  await page.waitForSelector(`${pane} [data-key="live-view-term"][aria-pressed="true"]`, { timeout: 5000 })
  await page.waitForSelector(`${pane} .live-shelf > [data-live-ask]:not([hidden])`, { timeout: 5000 });
  await page.waitForSelector(`${pane} [data-key="term-settings"]:not([hidden])`, { timeout: 5000 });
  await termFits(page, pane, `watch only, full screen at ${width}`);  // W-002 improve: no size can go out; it wraps
  if (await page.getAttribute(`${pane} [data-key="term-settings"]`, 'href') !== '#settings/addons/focus') throw new Error('Turn typing on does not lead to the Focus settings');
  if ((await page.textContent(`${pane} .term-say`)).trim() !== 'Watch only') throw new Error('the typing line says it twice: ' + await page.textContent(`${pane} .term-say`));
  if (await page.isVisible(`${pane} .live-shelf-list > .meta`)) throw new Error('"Nothing yet" shows under the question in the Results column');
  const title = await page.$eval(`${pane} .live-pt`, el => el.scrollWidth <= el.clientWidth + 1);
  if (!title) throw new Error('the title of the pane is cut in full screen');
  await extraShot(page, 'fd-35-fold-open', width);
  const inHead = async k => !!(await page.$(`${pane} .live-ctl > [data-key="${k}"]`));
  if (width <= 720) {  // a phone: no split and no pin in the header, so the title fits
    for (const k of ['live-pin', 'live-split-right', 'live-split-down']) if (await inHead(k)) throw new Error(`${k} is in the header at ${width}`);
  } else {
    for (const k of ['live-pin', 'live-split-right', 'live-split-down']) if (!(await inHead(k))) throw new Error(`${k} is not in the header at ${width}`);
    await page.click(`${pane} [data-key="live-split-right"]`);
    if (!(await page.evaluate(() => !!document.activeElement?.closest?.('#live-dock .live-pop')))) throw new Error('Split right leaves the keyboard outside its choice');
    await page.keyboard.press('Escape');
    if (!(await page.evaluate(() => document.activeElement?.dataset?.key === 'live-split-right'))) throw new Error('Esc in Split right does not go back to its button');
  }
  const wide = sel => page.$eval(sel, el => Math.round(el.getBoundingClientRect().width));
  const termBefore = await wide(`${pane} .live-pb[data-live-body]`);
  await page.click(`${pane} [data-key="live-fold-left"]`);
  await page.click(`${pane} [data-key="live-fold-right"]`);
  await page.waitForSelector(`${pane}[data-fold-left][data-fold-right]`, { timeout: 5000 });
  if (await wide(`${pane} [data-key="live-group"]`) > 56) throw new Error('the folded helper list is still wide');
  if (await wide(`${pane} .live-shelf`) > 56) throw new Error('the folded Results column is still wide');
  const termAfter = await wide(`${pane} .live-pb[data-live-body]`);
  if (termAfter < termBefore + 400) throw new Error(`folding gave the terminal ${termAfter - termBefore} px, expected the room of both sides`);
  if (!(await page.$(`${pane} .live-pb[data-live-body] > [data-live-ask]:not([hidden])`))) throw new Error('with Results folded the question is not above the terminal');
  if (await page.getAttribute(`${pane} [data-key="live-fold-right"]`, 'aria-label') !== 'Show results') throw new Error('the folded Results button does not say Show results');
  await page.mouse.move(width / 2, 400);  // no hover on an arrow while comparing them or in the picture
  await page.waitForTimeout(250);  // the hover colour fades out
  const looks = await page.evaluate(p => ['left', 'right'].map(sd => { const c = getComputedStyle(document.querySelector(`${p} [data-key="live-fold-${sd}"]`)); return [c.borderTopWidth, c.borderTopStyle, c.backgroundColor, c.outlineStyle, c.boxShadow].join(' '); }), pane);
  if (looks[0] !== looks[1]) throw new Error('the two fold arrows look different: ' + looks.join(' | '));
  await extraShot(page, 'fd-35-fold-closed', width);
  await page.reload();
  await page.waitForSelector(`${pane}[data-fold-left][data-fold-right]`, { timeout: 10000 });
  await page.click(`${pane} [data-key="live-fold-left"]`);
  await page.click(`${pane} [data-key="live-fold-right"]`);
  await page.waitForSelector(`${pane}:not([data-fold-left]):not([data-fold-right]) .live-shelf > [data-live-ask]:not([hidden])`, { timeout: 5000 });
  await page.click(`${pane} [data-key="live-view-chat"]`);
  await page.waitForSelector(`${pane} .live-pb[data-live-body] > [data-live-ask]:not([hidden])`, { timeout: 5000 });  // the chat keeps it on top
  await noSideways(page);
  await page.keyboard.press('Escape');
}

// Steps 29 to 32 (ORCH-663, the clean end-to-end test of the new Focus): what a person does besides the draft's own
// features, each found working on a fresh workspace with real helpers and kept here on the 24 stand-in sessions.
const panesNow = page => page.evaluate(() => window.LiveLayer.panes);
const inDock = page => page.evaluate(() => !!document.activeElement?.closest?.('#live-dock'));
// A second tab a step opens: its page errors and console errors fail the step like the first tab's.
function watchTab(p) {
  const bad = [];
  p.on('pageerror', e => bad.push(`second tab: page error: ${String(e.message).slice(0, 160)}`));
  p.on('console', m => { if (m.type() === 'error') bad.push(`second tab: console error: ${m.text().slice(0, 160)}`); });
  return () => { if (bad.length) throw new Error([...new Set(bad)].join(' | ')); };
}

// Step 25: at phone width one session shows at a time, right falls back to bottom, the wall's Add beside opens instead of splitting.
async function phone(page, dash, width) {
  await wallPage(page, dash, 'fd25', null, { ask: true });
  await page.click(`${tileOf('t_bar238')} [data-wall-open]`);
  await page.waitForSelector('[data-key="live-panel"]', { timeout: 5000 });
  if (width > 720) {
    await page.evaluate(() => window.LiveLayer.place('right'));
    await page.waitForTimeout(300);
    if (await page.evaluate(() => window.LiveLayer.mode) !== 'right') throw new Error('a wide screen cannot put the layer on the right');
    return;
  }
  await page.evaluate(() => { window.LiveLayer.place('right'); window.LiveLayer.beside('t_bar201'); });
  await page.waitForTimeout(300);
  const st = await page.evaluate(() => ({ mode: window.LiveLayer.mode, n: document.querySelector('[data-key="live-panel"]').dataset.n,
    shown: [...new Set([...document.querySelectorAll('#live-dock [data-key="live-panel"] [data-session]')].map(e => e.dataset.session))] }));
  if (st.mode !== 'bottom') throw new Error(`on a phone the layer went to ${st.mode}, not the bottom`);
  if (st.n !== '1') throw new Error(`on a phone ${st.n} sessions show at once, not one`);
  if (st.shown.length !== 1 || st.shown[0] !== 't_bar201') throw new Error(`Add beside on a phone should show ORCH-201 instead, it shows ${st.shown.join(', ')}`);
  if (await page.$('#live-dock [data-key="live-pane-place"]')) throw new Error('on a phone a pane still offers Place');
  // ORCH-1328: the layer is a sheet over most of the screen, the bar under it stays one row
  const sheet = await page.evaluate(() => {
    const p = document.querySelector('[data-key="live-panel"]').getBoundingClientRect(), bar = document.querySelector('#live-bar');
    const rows = new Set([...bar.querySelectorAll('button, a')].filter(b => b.getBoundingClientRect().height > 0).map(b => Math.round(b.getBoundingClientRect().top / 8)));
    return { share: p.height / window.innerHeight, rows: rows.size, barH: bar.getBoundingClientRect().height };
  });
  if (sheet.share < 0.55) throw new Error(`on a phone the layer covers only ${Math.round(sheet.share * 100)}% of the screen, not a sheet`);
  if (sheet.rows > 1 || sheet.barH > 64) throw new Error(`on a phone the Focus bar takes ${sheet.rows} rows`);
  await askCardsInPanes(page);
  await noSideways(page);
}

// Step 29: a ticket's address opened in a new tab shows the wall with that session in the layer; an address of a ticket
// that does not exist shows the wall and nothing breaks.
async function address(page, dash) {
  await liveBarState(page);
  await page.goto(dash + '/#addon/focus/t/t_bar201');
  await page.waitForSelector('[data-key="live-wall"] .wall-band', { timeout: 15000 });
  await page.waitForFunction(() => window.LiveLayer?.panes?.includes('t_bar201'), null, { timeout: 8000 })
    .catch(() => { throw new Error('the address of ORCH-201 did not open its session in the layer'); });
  await page.waitForSelector('#live-dock [data-key="live-panel"]', { timeout: 5000 });
  // ORCH-677 (checked since ORCH-701): the keyboard is in the session's pane
  await page.waitForFunction(() => !!document.activeElement?.closest('#live-dock .live-pane[data-session="t_bar201"]'), null, { timeout: 5000 })
    .catch(() => { throw new Error('the address of ORCH-201 opened its session but the keyboard is not in its pane'); });
  const other = await page.context().newPage();
  const otherOk = watchTab(other);
  try {
    await liveBarState(other);
    await other.goto(dash + '/#addon/focus/t/t_nothere1');
    await other.waitForSelector('[data-key="live-wall"] .wall-band', { timeout: 15000 });
    if ((await panesNow(other)).includes('t_nothere1')) throw new Error('an unknown ticket address opened an empty pane');
    await other.waitForFunction(() => /There is no ticket with this address\./.test(document.body.innerText), null, { timeout: 8000 })
      .catch(() => { throw new Error('an unknown ticket address does not say so'); });
    otherOk();
  } finally { await other.close(); }
}

// Step 30: keyboard only. Tab reaches a tile, Enter opens it with the keyboard in the layer, Esc goes back one step at
// a time until the bar, and the keyboard lands on the bar's Open.
async function keyboard(page, dash) {
  await wallPage(page, dash, 'fd30');
  let found = false;
  for (let i = 0; i < 120 && !found; i++) {
    await page.keyboard.press('Tab');
    found = await page.evaluate(() => document.activeElement?.dataset?.wallOpen === 't_bar238');
  }
  if (!found) throw new Error('Tab never reached the tile of ORCH-238');
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => window.LiveLayer?.panes?.includes('t_bar238'), null, { timeout: 5000 });
  await page.waitForTimeout(200);
  if (!(await inDock(page))) throw new Error('after Enter the keyboard is not in the layer');
  const mode0 = await page.evaluate(() => window.LiveLayer.mode), first = firstPlace(page.viewportSize().width);
  if (mode0 !== first) throw new Error(`Enter opened the layer ${mode0}, not ${first === 'right' ? 'on the right' : 'at the bottom'}`);
  await page.keyboard.press('Escape');
  await page.waitForTimeout(250);
  const mode1 = await page.evaluate(() => window.LiveLayer.mode);
  if (mode1 !== 'bar') throw new Error(`one Esc from the layer ${mode0} went to ${mode1}, not the bar`);
  // ORCH-3733: a phone has one bottom bar; the Live bar is put away with the sheet, so the keyboard lands on its tab
  const back = await page.evaluate(() => document.activeElement?.matches?.('[data-key="live-open"], #tabbar [data-tab="live"]'));
  if (!back) throw new Error('after Esc the keyboard is not on the bar\'s Open (on a phone: the Live tab)');
}

// Step 31: two tabs. A pin and a new name made in one tab show in the other on its next look (no reload).
async function twoTabs(page, dash) {
  const other = await page.context().newPage();
  const otherOk = watchTab(other);
  try {
    await wallPage(other, dash, 'fd31b');
    await wallPage(page, dash, 'fd31a');  // the stand-in server's pins start fresh here
    await page.click(`${tileOf('t_bar232')} [data-wall-pin]`);
    await page.evaluate(() => window.LiveLayer.open('t_bar232'));
    await page.click('#live-dock [data-live="rename"][data-session="t_bar232"]');
    await page.keyboard.press('ControlOrMeta+A');
    await page.keyboard.type('Usage page (mine)');
    await page.keyboard.press('Enter');
    await other.waitForFunction(() => window.LiveLayer?.pins?.includes('t_bar232'), null, { timeout: 10000 })
      .catch(() => { throw new Error('the pin made in one tab did not show in the other'); });
    await other.waitForFunction(() => /Usage page \(mine\)/.test(document.querySelector('[data-tile="t_bar232"]')?.innerText || ''), null, { timeout: 10000 })
      .catch(() => { throw new Error('the name given in one tab did not show in the other'); });
    otherOk();
  } finally { await other.close(); }
}

// Step 32: a session that ends while it is open: its tile leaves Working and its pane offers the Start choice.
// ORCH-3272: a helper this page saw working keeps its chat when it stops ("The helper stopped"); Fresh start in
// that pane opens the Start choice.
async function ended(page, dash) {
  await wallPage(page, dash, 'fd32');
  await page.evaluate(() => window.LiveLayer.open('t_bar235'));
  await page.waitForSelector('#live-dock [data-live-lines], #live-dock [data-key="live-panel"]', { timeout: 5000 });
  barEnded.add('t_bar235');
  await page.waitForSelector('#live-dock [data-key="live-start"], #live-dock [data-key="live-fresh"]', { timeout: 15000 })
    .catch(() => { throw new Error('the pane of a session that ended shows neither its stopped chat nor Start'); });
  if (await page.$('#live-dock [data-key="live-fresh"]')) {
    await page.click('#live-dock [data-key="live-fresh"]');
    await page.waitForSelector('#live-dock [data-key="live-start"]', { timeout: 10000 })
      .catch(() => { throw new Error('Fresh start in the pane of a session that ended does not offer Start'); });
  }
  const s = await page.getAttribute(tileOf('t_bar235'), 'data-s');
  if (s !== 'closed') throw new Error(`the tile of a session that ended says ${s}, not closed`);
  // ORCH-1358: the pane header follows the same session list: an ended session never says Working
  const head = await page.$eval('#live-dock .live-pane[data-session="t_bar235"]', el => el.querySelector('.pill')?.textContent || '');
  if (/Working/.test(head)) throw new Error('the pane of a session that ended still says ' + head);
}

// Steps 23 and 24 (ORCH-1329): the motion of draft D. A recorder in the page notes every animation that starts in the
// layer, on the wall and in the big overlay (CSS keyframes and script moves; colour changes on hover and a working
// spinner are no change and left out) and the layout shift that no click caused. The same tour runs both steps: the
// big overlay in the style guide opens and closes, a tile zooms into the layer, full screen and back, Add beside twice (the wall tile's own)
// and a pane closes (one session at a time on a phone), the layer goes back to the bar, a tile is pinned, and a tile
// opens again for the picture. Step 23: each change moves, only transform and opacity, at most 240 ms, layout shift at
// most 0.1. Step 24 (reduced motion): nothing moves, every change is still there at once, the last lines still update.
// "At once" counts the pictures the page draws between the click and the change, not milliseconds of the test's clock
// (ORCH-6540): a busy computer draws each picture later, and 400 ms then ran out with the change already there. A
// change that waits for a timer or a move is still late: 6 pictures are 100 ms on a free computer. Every change of the
// tour is in the first picture, also with the browser slowed down 12 times.
const AT_ONCE_FRAMES = 6;
/** In the page: counts drawn pictures and notes how many there were from the last click or key until `sel` is there. */
async function atOnceWatch(page) {
  await page.evaluate(() => {
    if (window.__once) return;
    const once = window.__once = { frame: 0, from: 0, sel: null, took: null };
    for (const type of ['click', 'keydown']) window.addEventListener(type, () => { once.from = once.frame; once.took = null; }, true);
    const tick = () => {
      once.frame += 1;
      if (once.sel && once.took === null && document.querySelector(once.sel)) once.took = once.frame - once.from;
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
}
/** Does `act` and waits for `sel`; throws when the change came later than at once. Returns the pictures it took. */
async function atOnce(page, sel, act) {
  await page.evaluate(s => { Object.assign(window.__once, { sel: s, took: null, from: window.__once.frame }); }, sel);
  await act();
  const took = await page.waitForFunction(() => window.__once.took, null, { timeout: 5000 }).then(h => h.jsonValue());
  if (took > AT_ONCE_FRAMES) throw new Error(`the change comes ${took} pictures after the click, not at once (at most ${AT_ONCE_FRAMES})`);
  return took;
}
const MOTION_OK = new Set(['transform', 'opacity', 'transformOrigin', 'offset', 'computedOffset', 'easing', 'composite']);
async function motionWatch(page) {
  await page.evaluate(() => {
    const seen = new WeakSet();
    window.__motion = []; window.__shift = 0;
    try {
      new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__shift += e.value; }).observe({ type: 'layout-shift' });
    } catch (e) { /* no layout-shift entries in this browser */ }
    const tick = () => {
      for (const a of document.getAnimations()) {
        if (seen.has(a)) continue;
        seen.add(a);
        if (typeof CSSTransition === 'function' && a instanceof CSSTransition && !/^(transform|opacity|translate|scale)$/.test(a.transitionProperty)) continue;  // hover colours
        const fx = a.effect, t = fx && fx.getTiming ? fx.getTiming() : {}, el = fx && fx.target;
        if (t.iterations === Infinity || !el || !el.closest) continue;
        if (!el.closest('#live-dock, [data-key="live-wall"], dialog.result-overlay')) continue;
        const cls = typeof el.className === 'string' ? el.className.split(' ')[0] : '';
        window.__motion.push({ what: cls || el.tagName.toLowerCase(), name: a.animationName || a.transitionProperty || 'script', ms: Number(t.duration) || 0,
          props: [...new Set(fx.getKeyframes().flatMap(k => Object.keys(k)))], at: performance.now() });
      }
      requestAnimationFrame(tick);
    };
    tick();
  });
}
const motionNow = page => page.evaluate(() => performance.now());
async function motionSince(page, at) {
  await page.waitForTimeout(350);  // the longest move is 240 ms
  return page.evaluate(t => window.__motion.filter(m => m.at >= t), at);
}
async function motionQuiet(page) {
  await page.waitForFunction(() => !document.getAnimations().some(a => a.playState === 'running' && a.effect && a.effect.getTiming().iterations !== Infinity
    && !(typeof CSSTransition === 'function' && a instanceof CSSTransition && !/^(transform|opacity|translate|scale)$/.test(a.transitionProperty))), null, { timeout: 3000 }).catch(() => {});
}
async function motionTour(page, dash, width, reduce) {
  const phone = width <= 720, moved = [];
  const step = async (label, act, want, shows) => {
    const at = await motionNow(page);
    await (reduce && shows ? atOnce(page, shows, act) : act()).catch(async e => {
      const dock = await page.evaluate(() => { const d = document.getElementById('live-dock'); return d ? `the layer is ${d.dataset.mode}, ${d.querySelectorAll('.live-pane').length} panes` : 'no layer'; }).catch(() => '');
      throw new Error(`${label}: ${e.message.split('\n')[0]} (${dock})`);
    });
    const got = await motionSince(page, at);
    moved.push(...got.map(m => ({ ...m, label })));
    if (reduce) {
      if (got.length) throw new Error(`with reduced motion "${label}" still moves: ${got.map(m => m.what + ' ' + m.name).join(', ')}`);
    } else if (want && !got.some(m => m.what === want)) {
      throw new Error(`"${label}" does not move (${want}); it moved: ${got.map(m => m.what + ' ' + m.name).join(', ') || 'nothing'}`);
    }
  };
  const pane = id => `.live-pane[data-session="${id}"]`;
  const inPane = (id, what) => `#live-dock ${pane(id)} [data-key="${what}"]`;
  const count = n => page.waitForFunction(k => document.querySelectorAll('#live-dock .live-pane').length === k, n, { timeout: 5000 });
  const full = async id => {
    await fullScreen(page, `#live-dock ${pane(id)}`);
  };
  // 1. the big overlay (style guide): opens and closes
  await page.goto(dash + '/styleguide/#result-widgets');
  await page.waitForSelector('#rw-grid .result[data-type="md"] .result-open', { timeout: 15000 });
  await motionWatch(page);
  const opener = '#rw-grid .result[data-type="md"] .result-open';
  await scrollTo(page, opener);
  await step('open the big overlay', async () => {
    await page.click(opener);
    await page.waitForSelector('dialog.result-overlay[open]', { timeout: 2000 });
  }, 'dialog');
  await page.keyboard.press('Escape');
  await page.waitForFunction(() => !document.querySelector('dialog.result-overlay[open]'), null, { timeout: 5000 });
  // 2. Focus: the live last lines keep coming (step 24 checks they still update)
  let tick = 0;
  await wallPage(page, dash, reduce ? 'fd24' : 'fd23', () => {
    const list = barSessions();
    tick += 1;
    const s = list.find(x => x.id === 't_bar232');
    s.lines = [...s.lines, '⏺ Checked part ' + tick];
    return list;
  });
  await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 10000 });
  await motionWatch(page);
  if (reduce) {
    await atOnceWatch(page);
    const peek = `${tileOf('t_bar232')} [data-wall-peek]`, n = await page.textContent(peek);
    await page.waitForFunction(([sel, was]) => (document.querySelector(sel)?.textContent || '') !== was, [peek, n], { timeout: 10000 })
      .catch(() => { throw new Error('with reduced motion the last lines on the tile stop updating'); });
  }
  // the last argument of a step is what shows its change: with reduced motion it is there at once (atOnce)
  const opened = id => `#live-dock:is([data-mode="bottom"], [data-mode="right"]) ${pane(id)}`;
  await step('zoom a tile into the layer', async () => {
    await page.click(`${tileOf('t_bar232')} [data-wall-open]`);
    await page.waitForSelector(opened('t_bar232'), { timeout: 5000 });
  }, 'live-pane', opened('t_bar232'));
  await step('full screen', async () => {
    await full('t_bar232');
    await page.waitForSelector(`#live-dock[data-mode="full"] ${pane('t_bar232')}`, { timeout: 5000 });
  }, 'live-panel', `#live-dock[data-mode="full"] ${pane('t_bar232')}`);
  await step('leave full screen', async () => {
    await page.keyboard.press('Escape');
    await page.waitForSelector(opened('t_bar232'), { timeout: 5000 });
  }, 'live-panel', opened('t_bar232'));
  if (phone) {
    // one session at a time: Open beside takes the pane, the new one grows out of its tile
    await step('open another session from the wall', async () => {
      await page.click(`${tileOf('t_bar235')} [data-wall-beside]`);
      await page.waitForSelector('#live-dock ' + pane('t_bar235'), { timeout: 5000 });
    }, 'live-pane', '#live-dock ' + pane('t_bar235'));
  } else {
    await step('add a pane beside', async () => {
      await page.click(`${tileOf('t_bar235')} [data-wall-beside]`);
      await count(2);
    }, 'live-pane');
    await step('add a third pane', async () => {
      await page.click(`${tileOf('t_bar240')} [data-wall-beside]`);
      // up to four panes show at once, whatever the room (ORCH-2200), at the bottom and on the right alike
      await count(3);
      await page.waitForSelector('#live-dock ' + pane('t_bar240'), { timeout: 5000 });
    }, 'live-pane', '#live-dock ' + pane('t_bar240'));
    await step('close a pane', async () => {
      await page.click(inPane('t_bar240', 'live-close'));
      await count(2);
    }, 'live-pane');
  }
  await step('back to the bar', async () => {
    await page.focus(`#live-dock .live-pane [data-key="live-close"]`);
    await page.keyboard.press('Escape');
    await page.waitForSelector('#live-dock[data-mode="bar"]', { timeout: 5000 });
  }, 'live-panel', '#live-dock[data-mode="bar"]');
  if (await page.$('#live-dock .live-panel:not([data-leaving])')) throw new Error('the panel is still there after it closed');
  await step('pin a session', async () => {
    await page.click(`${tileOf('t_bar235')} [data-wall-pin]`);
    await page.waitForSelector(`[data-band="pin"] [data-tile="t_bar235"]`, { timeout: 5000 });
  }, 'wall-tile', '[data-band="pin"] [data-tile="t_bar235"]');
  // the picture: the session open in the layer again, after the move ended
  await step('zoom again for the picture', async () => {
    await page.click(`${tileOf('t_bar232')} [data-wall-open]`);
    await page.waitForSelector(opened('t_bar232'), { timeout: 5000 });
  }, 'live-pane', opened('t_bar232'));
  await motionQuiet(page);
  if (!reduce) {
    const long = moved.filter(m => m.ms > 240);
    if (long.length) throw new Error('these moves take longer than 240 ms: ' + long.map(m => `${m.label}: ${m.what} ${m.name} ${m.ms} ms`).join('; '));
    const other = moved.filter(m => m.props.some(p => !MOTION_OK.has(p)));
    if (other.length) throw new Error('these moves animate more than transform and opacity: ' + other.map(m => `${m.label}: ${m.what} ${m.name} (${m.props.join(', ')})`).join('; '));
  }
  const shift = await page.evaluate(() => window.__shift);
  if (shift > 0.1) throw new Error(`the layout shifts by ${shift.toFixed(3)} without a click (at most 0.1)`);
  await noSideways(page);
}

// ORCH-261 ship stop (fx-review-1280): Focus split at the bottom over Review cut the only card to one line, its answer
// buttons out of reach, and half the split was a pane that said only "No messages yet". While the page behind has cards
// to answer, the bottom panel keeps 412 px of the window above it (never under 340 px) and a pane with nothing in it
// yet folds to its chip on the bar; the selected pane always shows.
async function reviewReach(page, dash, width) {
  if (width <= 720) {  // a phone: the layer is a sheet over the page, one session at a time (step 25)
    await page.goto(dash + '/#review');
    await mainHasText(page);
    return noSideways(page);
  }
  // ORCH-228 has nothing in its chat yet (no finished step, no message, no question)
  // ORCH-4252: without the fixture's own deck card (the server now reads the real Review list): this step checks the
  // stand-in questions as before; a deck card under the bottom layer is cut to its title (issue linked on ORCH-4252)
  await liveBarState(page, st => {
    for (const t of st.tickets) if (t.id === 't_bar228') Object.assign(t, { checklist: [], history: [], questions: [] });
    if (st.review && typeof st.review === 'object') st.review = { ...st.review, cards: [] };
  });
  barAsk = true;  // the waiting tickets carry their open question: Review has cards to answer
  await page.goto(dash + '/#review');
  await page.evaluate(() => { try { Object.keys(localStorage).filter(k => k.indexOf('orch.live.layer') === 0).forEach(k => localStorage.removeItem(k)); } catch (e) { /* none */ } });
  await page.reload();
  await mainHasText(page);
  // the first waiting card: the stand-in question of ORCH-238 ("Also waiting for you"), or a deck card's answer bar
  const btn = 'main :is(.swipe-actions button, button:text-is("Keep the old name")):visible';
  await page.waitForSelector(btn, { timeout: 10000 });
  await page.waitForSelector('#live-dock #live-bar', { timeout: 10000 });
  await page.evaluate(() => { window.LiveLayer.open('t_bar228'); window.LiveLayer.beside('t_bar238'); });
  await page.waitForSelector('#live-dock:is([data-mode="bottom"], [data-mode="right"]) .live-pane', { timeout: 5000 });
  await page.evaluate(() => window.LiveLayer.place('bottom'));  // the place the person picked, as in the walk picture
  await page.waitForSelector('#live-dock[data-mode="bottom"] .live-panel[data-mode="bottom"]', { timeout: 5000 });
  await motionQuiet(page);
  const panes = await page.$$eval('#live-dock .live-pane', els => els.map(e => e.dataset.session));
  if (panes.join() !== 't_bar238') throw new Error('with cards to answer behind, the split shows ' + panes.join(', ') + '; the empty pane should wait on the bar');
  // the folded pane waits in the bar's Helpers menu (ORCH-2198: one menu, no chips)
  await page.click('#live-bar [data-lbar-list="helpers"]');
  await page.waitForSelector('#live-bar [data-key="lbar-pop"]', { timeout: 5000 });
  if (!await page.$('#live-bar [data-lbar-open="t_bar228"]')) throw new Error('the folded pane is not in the Helpers menu of the bar');
  await page.keyboard.press('Escape');
  const toast = await page.$$eval('#ui-toasts .ui-toast', els => els.map(e => e.innerText).join(' | '));
  if (/Room for/.test(toast)) throw new Error('the folded empty pane says it found no room: ' + toast);
  const m = await page.evaluate(() => {
    const panel = document.querySelector('#live-dock .live-panel'), dock = document.getElementById('live-dock');
    return { h: panel.offsetHeight, win: window.innerHeight, top: dock.getBoundingClientRect().top };
  });
  const cap = Math.max(340, Math.min(Math.round(m.win * 0.45), m.win - 460));
  if (m.h > cap + 1) throw new Error(`the bottom panel is ${m.h} px high over Review; at most ${cap} px keeps a card in reach`);
  // the card's answers sit above the layer, never under it (a deck's answer bar sticks to the bottom of the page area);
  // the page scrolls the card into reach
  await scrollTo(page, btn, true);
  await page.waitForTimeout(300);
  const r = await page.locator(btn).first().boundingBox();
  const top = await page.evaluate(() => document.getElementById('live-dock').getBoundingClientRect().top);
  if (!r || r.y + r.height > top + 1 || r.y < 0) throw new Error(`the card's answer button is not in reach above the layer (button ${r && Math.round(r.y)}-${r && Math.round(r.y + r.height)}, layer from ${Math.round(top)})`);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(200);
  const card = await page.locator(btn).first().evaluate(b => Math.round((b.closest('.swipe-card, .card-row, .card') || b).getBoundingClientRect().top));
  if (card > top - 120) throw new Error(`the first card starts at ${card} px, the layer at ${Math.round(top)}: no room to read it`);
  await noSideways(page);
}
const STEPS = [
  {
    n: 1, pic: 'fd-01-dashboard', area: 'start', title: 'The dashboard opens', feature: [],
    do: ['Open the dashboard link of the test workspace.'],
    see: ['Home shows its content, no loading shape stays.', 'At 390 wide nothing scrolls sideways.'],
    async run({ page, dash }) {
      await page.goto(dash + '/#home');
      await mainHasText(page);
      await noSideways(page);
    },
    draft: { q: '?page=home' },
  },
  {
    n: 2, pic: 'fd-02-focus-new', area: 'start', title: 'Focus opens as the new Focus', feature: [],
    do: ['Open Focus from the side bar (at phone width from its address).'],
    see: ['Focus opens as the new Focus (the wall of step 4 fills it), with no Preview mark.', 'No old Focus page shows.',
      'At 390 wide nothing scrolls sideways.'],
    async run({ page, dash }) {
      await focusIsNew(page, dash);
    },
  },
  {
    n: 3, pic: 'fd-03-no-switch', area: 'start', title: 'Focus has no Preview switch', feature: [],
    do: ['Open Settings, Add-ons, Focus.'],
    see: ['The Typing switch is there; there is no Preview switch and no word Preview.'],
    async run({ page, dash }) {
      await focusIsNew(page, dash);
      await noPreviewSwitch(page);
    },
  },
  {
    n: 4, pic: 'fd-04-wall', area: 'wall', title: 'The live wall in bands', feature: [1],
    do: ['Open Focus.', 'Watch a working tile for 10 seconds.'],
    see: ['Bands in this order: Pinned, Needs you and working, In line, Idle and no session.',
      'One summary line on top, with the number of helpers and how many of them work.', 'Each tile says in one plain sentence what its helper does.',
      'A working tile adds its newest last line by itself.'],
    async run({ page, dash }) {
      await wall(page, dash);
    },
    draft: { q: '?page=focus' },
  },
  {
    n: 5, pic: 'fd-05-needs-you', area: 'wall', title: 'A session that needs you is an orange tile', feature: [2],
    do: ['Find the tile of the helper that waits for an answer.', 'Open it and answer.'],
    see: ['The tile is orange and first after the pinned ones.', 'Its sentence is the question.',
      'Nothing can be answered on the wall itself; the layer shows the question with its options and a field for an own answer.',
      'One click on an option answers it; the question leaves the pane and the tile turns back to Working.'],
    async run({ page, dash }) {
      await needsYou(page, dash);
    },
    // the draft picture ends like the built step: the wall with the orange tile (ORCH-1568)
    draft: { q: '?page=focus' },
  },
  {
    n: 6, pic: 'fd-06-focus-button', area: 'wall', title: 'Focus button on a ticket and Open ticket on a session',
    feature: [3],
    do: ['Open Tickets: the rows have no button. Open a ticket and press its Focus button.', 'Do the same on a waiting ticket and answer with the keyboard, then Esc.',
      'Open a ticket page and press its Focus button.', 'In the session press Open ticket, also from full screen.'],
    see: ['A ticket row ends in one state mark and has no button (owner, 28 Nov). A ticket page with a helper working has Watch in Focus; without one, Open in Focus (one start button, ORCH-1466).',
      'The session opens in the layer and the page stays.', 'After the answer the keyboard stays in the session; Esc steps back to the bar.',
      'Open ticket goes back to the same ticket page; the session stays open.'],
    async run({ page, dash, width }) {
      await focusButton(page, dash, width);
    },
    draft: { q: '?page=ticket&tk=ORCH-189' },
  },
  {
    n: 7, pic: 'fd-07-pin-name', area: 'wall', title: 'Pin a session and give it your own name', feature: [9],
    do: ['Pin a working session.', 'Click its name, type a new one and press Enter.'],
    see: ['The pinned session moves to the Pinned band and comes first in its group of the bar\'s Helpers menu.', 'The new name shows on its tile, its pane and its row in the Helpers menu.',
      'Both stay after a reload; Unpin moves it back.'],
    async run({ page, dash, width }) {
      await pinName(page, dash, width);
    },
    draft: { q: '?page=focus&cur=Manager&view=zoom&ren=1' },
  },
  {
    n: 8, pic: 'fd-08-many', area: 'wall', title: 'Works with 24 and more sessions', feature: [11],
    do: ['Use a workspace with 24 sessions.', 'Type a word in the filter.', 'Collapse the In line band.'],
    see: ['The wall scrolls; bands collapse and stay collapsed.', 'The filter keeps only the matching tiles.',
      'Counts read right: "1 session", "2 sessions".'],
    async run({ page, dash, width }) {
      await manySessions(page, dash, width);
    },
    draft: { q: '?page=focus&many=1' },
  },
  {
    n: 9, pic: 'fd-09-bar', area: 'bar', title: 'The bar under every page', feature: [7, 11],
    do: ['Open Home, then Tickets, then Review.', 'Press Helpers in the bar.', 'Type in the menu\'s search.'],
    see: ['The bar is under every page, calm, on one line that never wraps.',
      'One Helpers menu (ORCH-2198) instead of chips and counts; a ◆ on it when something needs you.',
      'The menu groups the sessions as Needs you, Working and Quiet with their counts, opens inside the window and has a search.'],
    async run({ page, dash }) {
      await liveBarState(page);
      for (const where of ['#home', '#tickets', '#review']) {
        await page.goto(dash + '/' + where);
        await mainHasText(page);
        await page.waitForSelector('#live-bar .lbar-sw', { timeout: 10000 });
        await barIsOneRow(page);
        await noSideways(page);
        await extraShot(page, 'page-' + where.slice(1), page.viewportSize().width);  // ORCH-1643: Home, Tickets and Review under the bar
      }
      // ORCH-2198: the Helpers button says something needs you; its menu groups the sessions with their counts
      const name = await page.getAttribute('#live-bar [data-lbar-list="helpers"]', 'aria-label');
      if (name !== 'Helpers: something needs you') throw new Error(`the Helpers button says "${name}"`);
      await page.click('#live-bar [data-lbar-list="helpers"]');
      await page.waitForSelector('#live-bar .lbar-pop .lbar-row', { timeout: 5000 });
      const heads = await page.$$eval('#live-bar .lbar-gh > span', els => els.map(e => e.textContent.trim()));
      // W-049 (owner, 28 Nov): two labelled groups, Working helpers (always shown) then Needs you
      if (heads.join(' | ') !== 'Working helpers | Needs you') throw new Error(`the Helpers menu groups read "${heads.join(' | ')}"`);
      const box = await page.$eval('#live-bar .lbar-pop', el => { const r = el.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, h: innerHeight }; });
      if (box.top < 0 || box.bottom > box.h + 1) throw new Error(`the Helpers menu is not inside the window (${JSON.stringify(box)})`);
      await page.fill('#live-bar [data-lbar-q]', 'logo');
      await page.waitForFunction(() => document.querySelectorAll('#live-bar .lbar-row').length === 1, null, { timeout: 5000 });
      if (!/New logo on every page/.test(await page.textContent('#live-bar .lbar-list'))) throw new Error('the search does not find "logo"');
      await page.fill('#live-bar [data-lbar-q]', '');
      await page.waitForFunction(n => document.querySelectorAll('#live-bar .lbar-row').length >= n, 9, { timeout: 5000 });
      await noSideways(page);
    },
    draft: { q: '?page=home&many=1&list=helpers' },
  },
  {
    n: 10, pic: 'fd-10-layer', area: 'layer', title: 'The layer at the bottom, on the right, full screen, to the bar, to the side',
    feature: [7],
    do: ['Open a session from the bar.', 'Change to Tickets, Review and Home.', 'Use Place: bottom, right, full screen; press Esc twice.',
      'Open it again, put it on the bar only (More), then put it to the side and open it from the edge.', 'Make it larger, then reload the page.'],
    see: ['Each place works and the page stays usable behind it; on a phone there is no right.', 'The layer stays open while the page changes.',
      'Esc goes back one step: full screen, then the panel, then the bar.', 'In full screen Tab stays in the layer.',
      'Bar only (in More, Where Focus sits) leaves only the bar; to the side leaves a slim edge.', 'After the reload the layer opens where it was last, at the same size.'],
    async run({ page, dash, width }) {
      await layer(page, dash, width);
    },
    draft: { q: '?page=home&mode=right&menu=pos' },
  },
  {
    n: 11, pic: 'fd-11-zoom', area: 'layer', title: 'Zoom and full screen, Esc goes one step back', feature: [8],
    do: ['Click a tile on the wall.', 'Press full screen.', 'Press Esc twice.'],
    see: ['The tile opens large in the layer, the keyboard in it.', 'Full screen keeps only a slim strip of the other sessions.',
      'Each Esc goes back one step: full screen, then the layer, then the wall.'],
    async run({ page, dash, width }) {
      await zoom(page, dash, width);
    },
    draft: { q: '?page=focus&cur=ORCH-232&view=zoom&term=1&mode=full' },
  },
  {
    n: 12, pic: 'fd-12-split', area: 'split', title: 'Split into up to four sessions with the pane controls', feature: [7],
    do: ['In the layer press Split right, pick Chat with... and a session; do it three times.', 'Change to Tickets, Review and Home.', 'On one pane use pin, Where Focus sits (More), Bar only and close.'],
    see: ['Two, three, then four panes sit next to each other with a thin divider between them; panes keep the order they were opened in.', 'Every pane has Full screen, Split right, Split down, Pin, Close and More; under 720 px Split and Pin are in More.',
      'With four panes Split is not greyed: its menu says four is the most and to close one first.',
      "Split offers a new Plain terminal only where 'Let me type into the plain terminal' is turned on in Settings.",
      'The split stays while the page changes.', 'Closing a pane gives its room to the others.',
      'On a phone one session shows at a time and there is no split and no pin in the header.',
      'A waiting question shows its orange card with answer buttons in every pane; the header is one row of icon buttons beside the title.'],
    async run({ page, dash, width }) {
      await split(page, dash, width);
    },
    draft: { q: '?page=home&mode=bottom&split=3' },
  },
  {
    n: 13, pic: 'fd-13-stays-open', area: 'layer', title: 'Focus stays open with typed text and split while you change pages',
    feature: [7],
    do: ['Open two sessions side by side, type a message without sending.', 'Change to Home, Tickets and Review, then press Back.'],
    see: ['The layer, its split and the typed text stay as they were.', 'The page itself does not reload (no flash).',
      'Back and links work like before.'],
    async run({ page, dash, width }) {
      await staysOpen(page, dash, width);
    },
    draft: { q: '?page=review&mode=bottom&split=2' },
  },
  {
    n: 14, pic: 'fd-14-start', area: 'sessions', title: 'Start: continue, fresh start or an earlier session', feature: [4, 12],
    do: ['Open a ticket whose helper ran and stopped, and press Fresh start.', 'Look at the three choices and the earlier sessions list.',
      'Pick tool and model and start fresh.'],
    see: ['One question: continue the last conversation, fresh start, or reopen an earlier session.',
      'Up to 10 earlier sessions with date and step.', 'The usual tool and model are preselected: one click starts it.',
      'How many helper places are in use; when all are taken, how many wait in line, and a start waits in line.'],
    async run({ page, dash }) {
      await startChoice(page, dash);
    },
    okConsole: /status of 422 \(Unprocessable/i,  // the start that waits in line: orch refuses it and puts it in line
    draft: { q: '?page=focus&cur=ORCH-189&view=zoom&ask=1' },
  },
  {
    n: 15, pic: 'fd-15-no-ticket', area: 'sessions', title: 'Sessions without a ticket', feature: [6],
    do: ['Open the New menu in the bar.', 'Start an Empty helper, a Chat helper, a Plain terminal and the Manager.',
      'Open Focus and press one of the four buttons at its top.'],
    see: ['The four choices are at the top of Focus and in the New menu.', 'Each new session opens in the layer and is pinned by itself.',
      'One that is open already says "Already open: go to it" and is not started twice.'],
    async run({ page, dash, width }) {
      await noTicket(page, dash, width);
    },
    draft: { q: '?page=focus&menu=new' },
  },
  {
    n: 16, pic: 'fd-16-tool-model', area: 'sessions', title: 'Tool, model and open time on every session', feature: [12],
    do: ['Open a session that needs you from the bar.', 'Look at the pane: its last lines; open the status pill for model, step and open time.',
      'Press Stop in the pane; open an idle session and read its Stop button.',
      'Press the status pill of a working session and pick another model there.'],
    see: ['The open question and the last lines of its screen; no line of tool and model under them.',
      'Press the status pill in the header: the model (for example "Opus"), the step, how long it is open and how long it stays (warm while it works, or when it closes for being idle), and Open ticket.',
      'All of it stays current while you look; the keyboard place does not jump.',
      'Stop in the pane stops its helper; an idle helper\'s button says Stop idle helper.',
      'A new model applies when the helper finishes its current step (or at its next start) and says so.'],
    async run({ page, dash }) {
      await paneData(page, dash);
      await page.unrouteAll({ behavior: 'ignoreErrors' });
      await page.goto('about:blank');  // the same #home address would not load the page again
      await toolModel(page, dash);
    },
    draft: { q: '?page=focus&cur=ORCH-247&view=zoom&pm=ORCH-247:model' },
  },
  {
    n: 17, pic: 'fd-17-chat', area: 'chat', title: 'Chat: messages and ticket events, questions answered inside', feature: [5],
    do: ['Open a session: it opens in Chat.', 'Answer its waiting question in the orange card and send a message.',
      'Switch to Terminal, reload, switch back to Chat.'],
    see: ['Plain messages with time; done steps and other events as lines between them; the pull request inside the message.',
      'The waiting question is an orange card above the chat, not a message; once answered it moves into the chat as yours.',
      'A sent message shows at once; Terminal shows the helper’s screen and the choice stays after a reload.',
      'Tab never stops on the page under the layer, and a long chat scrolls with the keyboard.'],
    run: ({ page, dash }) => chatView(page, dash),
    draft: { q: '?page=focus&cur=ORCH-228&view=zoom' },
  },
  {
    n: 18, pic: 'fd-18-message-box', area: 'message box', title: 'Files and screenshots in the message box, with a preview before sending',
    feature: [13],
    do: ['Attach a file, paste a screenshot, drop a second file.', 'Remove one, then send.', 'Reload the page.'],
    see: ['Each one shows as a small preview before sending.', 'Removing one takes it out; the sent message carries the rest.',
      'The box says its limits in plain words; a file over 25 MB is refused.', 'The sent message and its files stay after a reload.'],
    run: ({ page, dash }) => messageBox(page, dash),
    draft: { q: '?page=focus&cur=ORCH-238&view=zoom&att=1' },
  },
  {
    n: 19, pic: 'fd-19-voice', area: 'voice', title: 'Voice into the message box', feature: [13],
    do: ['With the relay on, press the microphone and speak.', 'Stop, read the words in the box, edit them.', 'Turn the relay off.'],
    see: ['While listening the button says so and Esc cancels.', 'The words land in the box and are never sent by themselves.',
      'With the relay off there is no microphone.', 'A blocked microphone or nothing heard is one plain sentence.'],
    run: ({ page, dash }) => voiceBox(page, dash),
    draft: { q: '?page=focus&cur=ORCH-238&view=zoom&voice=done' },
  },
  {
    n: 20, pic: 'fd-20-widgets', area: '16 widgets', title: 'All 16 result widgets, small and big', feature: [10],
    do: ['Open the style guide, section Results.', 'Open each widget big, use the arrows to go to the next one, close with Esc.'],
    see: ['One small widget for each of the 16 kinds: ' + WIDGETS.join(', ') + '.',
      'Each opens big in an overlay; arrows step through, Esc closes and gives the focus back.',
      'Empty, loading and error look like the style guide states.'],
    run: ({ page, dash }) => widgetsGuide(page, dash),
    // the pane shows the demo ticket's results (ORCH-1616): a helper's web page in its frame keeps its script refused on purpose
    okConsole: /Blocked script execution in '[^']*\/view\/t_widget16\//,
    draft: { q: '?page=widgets' },
  },
  {
    n: 21, pic: 'fd-21-widgets-ticket', area: '16 widgets', title: 'The same widgets on a tile, in the chat and on a ticket page', feature: [10],
    do: ['Open Focus and look at the tile of a ticket with results; open its result big.',
      'Open the session: each finished step carries its results inside its message; open one big.',
      'Open the ticket page and open one result big.'],
    see: ['The tile shows the newest result small and how many more there are.',
      'The chat shows the files, check runs and pull request of a step inside that step\'s message.',
      'The ticket page shows every result of the ticket as the same widgets as Focus, all 16 kinds from its real files, evidence and links.',
      'The big overlay is the same one everywhere: arrows step through, Esc closes and gives the focus back.'],
    run: ({ page, dash, width }) => widgetsTicket(page, dash, width),
    // a helper's web page shows in a frame with an empty sandbox: its own script is refused on purpose
    okConsole: /Blocked script execution in '[^']*\/view\/t_widget16\//,
    draft: { q: '?page=ticket&tk=ORCH-228&res=ORCH-228:0' },
  },
  {
    n: 22, pic: 'fd-22-terminal', area: 'terminal', title: 'A real terminal: type, select, copy and paste', feature: [5],
    do: ['Switch a session to Terminal.', 'Press a key: nothing is sent (watching only).', 'Click into the screen, type a command and press Enter.',
      'Paste two lines.', 'Select text and copy it.'],
    see: ['The helper\'s real screen with its colours; it starts watching only.', 'Keys go to the helper only after a click into the screen (a small keyboard icon shows while typing).',
      'A paste goes in at once as one block, without its last line end and without a question.', 'Selecting and copying works like on any page; Copy copies the selection or the screen.',
      'The screen follows the size of its pane, also in watch only (ORCH-2461).', 'Only a signed-in person reaches it, from any computer (R4.1a).',
      'The terminal fits its pane: no sideways scroll at any width, with the menu open or closed, also while the helper\'s screen is wider (it wraps at the pane, W-002).'],
    async run({ page, dash, width }) {
      await terminalView(page, dash, width);
    },
    draft: { q: '?page=focus&cur=ORCH-232&view=zoom&term=1' },
  },
  {
    n: 23, pic: 'fd-23-motion', area: 'motion', title: 'Opening, zooming, pinning and splitting animate', feature: [7, 8, 9],
    do: ['Open a result big and close it.', 'Zoom a tile into the layer, go full screen and back.',
      'Add two panes beside and close one (a phone: open another session from the wall).', 'Put the layer back in the bar, pin a session, zoom a tile again.'],
    see: ['Each change moves smoothly and quickly, nothing jumps: the pane grows out of its tile, the panes slide to their new place, the panel fades out when it closes, a pinned tile slides to the Pinned band.',
      'Only transform and opacity move, each move at most 240 ms, layout shift at most 0.1.', 'The picture is taken after the move ends.'],
    async run({ page, dash, width }) {
      await motionTour(page, dash, width, false);
    },
    draft: { q: '?page=focus&cur=ORCH-228&view=zoom' },
  },
  {
    n: 24, pic: 'fd-24-reduced-motion', area: 'reduced motion', title: 'With reduced motion everything stays still',
    feature: [7, 8, 9], reduce: true,
    do: ['Turn on reduced motion in the system settings.', 'Repeat step 23.'],
    see: ['Every change happens at once, without movement.', 'The live last lines still update.'],
    async run({ page, dash, width }) {
      await motionTour(page, dash, width, true);
    },
    draft: { q: '?page=focus&cur=ORCH-228&view=zoom' },
  },
  {
    n: 25, pic: 'fd-25-phone', area: 'phone width', title: 'Phone width: one session at a time', feature: [7],
    do: ['At 390 wide open Focus, open a session, then try to put the layer on the right.'],
    see: ['The wall is one column.', 'The layer opens at the bottom and shows one session; right falls back to bottom.',
      'Nothing scrolls sideways; every button can be reached.',
      'The layer is a sheet over most of the screen with the question card and its buttons; the Focus bar under it stays one row.'],
    async run({ page, dash, width }) {
      await phone(page, dash, width);
    },
    draft: { q: '?page=focus&cur=ORCH-238&mode=right' },
  },
  {
    n: 26, pic: 'fd-26-history', area: 'sessions', title: 'Earlier sessions in the History tab, reopened with one click', feature: [4],
    do: ['Open a session in the layer, press More and then History.', 'Press Reopen on an earlier session.'],
    see: ['Up to 10 sessions of the ticket, newest first, each with its time, first message and number of messages.',
      'The session in use says In use; one that is not on this computer has no Reopen.',
      'Reopen starts the helper on that conversation and the list closes.'],
    async run({ page, dash }) {
      await history(page, dash);
    },
    draft: { q: '?page=focus&cur=ORCH-189&view=zoom&ask=1' },
  },
  {
    n: 27, pic: 'fd-27-model-choice', area: 'sessions', title: 'Change the model of a running session', feature: [12],
    waits: T.sessions,
    do: ['Open the model choice of a running session.'],
    see: ['A new model applies from the next fresh start and says so.'],
    draft: { q: '?page=focus&cur=ORCH-247&view=zoom&pm=ORCH-247:model' },
  },
  {
    n: 28, pic: 'fd-28-groups', area: 'layer', title: 'An epic and its helpers in one place', feature: [],
    do: ['Open Focus while an epic has a main helper and helpers on its tickets.', 'Click the epic\'s tile.',
      'Click another helper in the list beside the session, then write it a message.'],
    see: ['The epic is one tile with its helpers counted ("3 helpers · 2 small helpers"), orange while one of them needs you.',
      'The click opens the helper that needs you, with the main helper, every helper, the small helpers (watch only) and Earlier sessions beside it.',
      'A click on a helper shows it in the same pane; the message box says who gets the message.',
      'On a phone the list is one line that scrolls inside itself.'],
    async run({ page, dash, width }) {
      await groups(page, dash, width);
    },
    draft: { q: '?page=focus&cur=ORCH-228&view=zoom' },
  },
  {
    n: 29, pic: 'fd-29-address', area: 'layer', title: 'The address of a ticket opens its session', feature: [3],
    do: ['Open the address of a ticket\'s session (#addon/focus/t/<ticket>) in a new tab.', 'Open the address of a ticket that does not exist.'],
    see: ['The wall shows with that session open in the layer, the keyboard in its pane.',
      'An unknown ticket shows the wall, opens nothing and says "There is no ticket with this address. Find it on the Tickets page." with an Open Tickets button'],
    async run({ page, dash }) {
      await address(page, dash);
    },
    draft: { q: '?page=focus&cur=ORCH-201&view=zoom' },
  },
  {
    n: 30, pic: 'fd-30-keyboard', area: 'wall', title: 'Keyboard only: wall, layer and back to the bar', feature: [8],
    do: ['Without a mouse, press Tab until a tile is marked, then Enter.', 'Press Esc until the layer is back in the bar.'],
    see: ['Enter opens the session in the layer with the keyboard in it.', 'Each Esc goes back one step; at the end the keyboard is on the bar.'],
    async run({ page, dash }) {
      await keyboard(page, dash);
    },
    // the draft picture ends like the built step: back at the bar over the wall (ORCH-1568)
    draft: { q: '?page=focus' },
  },
  {
    n: 31, pic: 'fd-31-two-tabs', area: 'sessions', title: 'Two tabs: a pin and a name show in both', feature: [11],
    do: ['Open Focus in two tabs.', 'In one, pin a session and give it a name.'],
    see: ['The other tab shows the pin and the name within a few seconds, without a reload.'],
    async run({ page, dash }) {
      await twoTabs(page, dash);
    },
    draft: { q: '?page=focus' },
  },
  {
    n: 32, pic: 'fd-32-ended', area: 'sessions', title: 'A session that ends while it is open', feature: [4],
    do: ['Open a working session in the layer.', 'Let its helper stop.'],
    see: ['Its tile leaves Working and says No session.', 'Its pane header no longer says Working.', 'Its pane offers the Start choice.'],
    async run({ page, dash }) {
      await ended(page, dash);
    },
    draft: { q: '?page=focus&cur=ORCH-235&view=zoom&ask=1' },
  },
  {
    n: 33, pic: 'fd-33-permissions', area: 'sessions', title: 'Start the Manager in a chosen permission mode', feature: [6],
    do: ['Open the New menu in the bar and pick Bypass permissions in its Permissions row.', 'Start the Manager.',
      'In its pane press the status pill and pick Auto under Permissions.', 'In a workspace that allows at most Auto, open the New menu.'],
    see: ['The row shows the tool\'s modes: Default, Accept edits, Auto, Bypass permissions.',
      'Bypass permissions shows one plain warning the first time; the Manager starts in it and the status popover of its pane marks Bypass permissions (it says a change restarts the helper).',
      'Auto ends the session and goes on with the same conversation; the popover marks Auto.',
      'Bypass permissions is off when the workspace does not allow it and says why.'],
    async run({ page, dash, width }) {
      await permModes(page, dash, width);
    },
    draft: { q: '?page=focus&menu=new' },
  },
  {
    n: 34, pic: 'fd-34-shelf', area: 'chat', title: 'Results shelf beside or above the chat', feature: [10],
    do: ['Open a session whose ticket has no results, then one with a pull request.', 'Place Focus at the bottom, on the right, in full screen; then on a phone.'],
    see: ['Without results the column beside the chat says "Nothing yet. Pictures, pages and tables show up here."; the strip above the chat (on the right, on a phone) takes no row (ORCH-2314).',
      'The results sit on a shelf called Results, the same widgets as on the ticket page; a click opens them big.',
      'At the bottom (from 900 px wide) a 360 px column beside the chat; in full screen a 320 px column; on the right and on a phone a one-row strip above the chat.'],
    run: ({ page, dash, width }) => shelfView(page, dash, width).catch(async e => { await extraShot(page, 'fd-34-shelf-failed', width).catch(() => {}); throw e; }),
    draft: { q: '?page=focus&cur=ORCH-228&view=zoom' },
  },
  {
    n: 35, pic: 'fd-35-fold', area: 'terminal', title: 'More room for the terminal: fold the sides away', feature: [],
    do: ['Open a helper of an epic that waits for an answer, in full screen, and pick Terminal.',
      'Press the arrow beside the helper list and the one beside Results; reload the page; press them again.'],
    see: ['In the Terminal view the waiting question sits at the top of the Results column, not above the terminal; "Nothing yet" hides under it.',
      'The pane title shows whole; on a phone there is no split and no pin in the header. The terminal line says "Watch only" beside Turn typing on.',
      'Each side folds to a narrow strip with its arrow (both arrows look the same) and the terminal takes the room; the question goes back above the terminal while Results is folded.',
      'After a reload the sides stay folded; the arrows open them again. On a phone there is nothing to fold.'],
    run: ({ page, dash, width }) => foldView(page, dash, width).catch(async e => { await extraShot(page, 'fd-35-fold-failed', width).catch(() => {}); throw e; }),
    draft: { q: '?page=focus&cur=ORCH-228&view=zoom' },
  },
  {
    n: 36, pic: 'fd-36-review-reach', area: 'layer', title: 'Focus at the bottom over Review keeps the cards in reach', feature: [],
    do: ['Open Review while cards wait on you.', 'Open a session that waits on you and split one with nothing in it yet beside it; place Focus at the bottom.'],
    see: ['The panel keeps the page heading and a card above it; the card\'s answer buttons sit above the panel, never under it.',
      'The pane with nothing in it yet waits as a chip on the bar; the session that waits on you fills the panel.'],
    draft: { q: '?page=review&mode=bottom' },
    run: ({ page, dash, width }) => reviewReach(page, dash, width).catch(async e => { await extraShot(page, 'fd-36-review-reach-failed', width).catch(() => {}); throw e; }),
  },
];

module.exports = { STEPS, AREAS, SIZES, WIDGETS, noSideways, mainHasText, liveBarState, barIsOneRow, liveFocus, toastCovers, atOnceWatch, atOnce };
