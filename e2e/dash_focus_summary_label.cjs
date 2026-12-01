// ORCH-2661: a Focus pane whose helper keeps no readable conversation shows "Summary from the ticket" (with Open
// terminal) above its chat. After a reload the pane is drawn again while orch reads the conversation (/api/talk); the
// answer used to fill the box that was drawn before, so the label came only with the next state change. Real dashboard
// web files in Chromium (own browser, mock keychain), every request answered in memory, Focus on with one ticket pane.
// The test holds /api/talk until the pane was drawn again, then answers: the label is there at once (no other state
// change), and every later redraw paints it in its first paint (the page already has the answer). Then a reload: the
// same again.
// usage: [PW_DIR=..] [SHOTS_DIR=..] node --test e2e/dash_focus_summary_label.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-focus-summary-label');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const FOCUS = {name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: {path: '/', label: 'Open Focus', live_session: true},
  dashboard: {label: 'Focus', icon: 'target', order: 20}};
const LABEL = 'Summary from the ticket';

function playwright() {
  try { return require(path.join(PW, 'playwright')); } catch (e) { /* the global install */ }
  return require(path.join(require('node:child_process').execFileSync('npm', ['root', '-g'], {encoding: 'utf8'}).trim(), 'playwright'));
}

// Watches every chat box of the ticket the page puts in: whether the label was in it when it first showed (a
// MutationObserver runs after the code that drew and filled it), and marks each box so a redraw can be told apart.
function watchBoxes(tid) {
  window.__boxes = [];
  const seen = new WeakSet();
  const look = () => {
    for (const b of document.querySelectorAll('[data-live-chat]')) {
      if (b.dataset.liveChat !== tid || seen.has(b)) continue;
      seen.add(b);
      b.__n = window.__boxes.length;
      window.__boxes.push({label: !!b.querySelector('.live-chat-src'), at: performance.now()});
    }
  };
  new MutationObserver(look).observe(document, {childList: true, subtree: true});
  look();
}

async function open(browser, tid, talkHold) {
  const state = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete state._note; delete state.chat_activity; delete state.act_answer;
  state.addons.push(FOCUS);
  state.settings.addons.push(FOCUS);
  const t = state.tickets.find(x => x.id === tid);
  state.runs = {...(state.runs || {}), [tid]: {ticket: tid, running: true, state: 'alive', pending: [], claim: {agent: 'agent:other', mode: 'live'}}};
  let reads = 0;  // each sessions read says something new, so the pane is drawn again (a status change)
  const context = await browser.newContext({viewport: {width: 1280, height: 800}});
  await context.addInitScript(([tid]) => {
    const v = JSON.stringify({mode: 'bottom', last: 'bottom', height: 420, panes: [tid], cur: tid});
    try { if (!sessionStorage.getItem('seeded')) { for (const ws of ['', '.Pilatus', '.pilatus']) localStorage.setItem('orch.live.layer' + ws, v); sessionStorage.setItem('seeded', '1'); } } catch (e) { /* none */ }
  }, [tid]);
  await context.addInitScript(watchBoxes, tid);
  const talks = [];
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
    if (url.origin !== BASE) return route.abort();
    if (url.pathname === '/api/state') return json(state);
    if (url.pathname === '/api/sessions') {
      reads += 1;
      return json({sessions: [{id: tid, key: t.key, title: t.title, status: 'working', word: 'Working', detail: '', step: 'Step ' + reads,
        waiting_on: [], question: null, lines: ['line ' + reads], tool: 'Other tool', model: null, mode: 'live', no_live: null,
        opened_at: null, open_seconds: null, idle_seconds: null, closes_in_seconds: null, last_at: null, pinned: false, name: null,
        kind: '', parent: null, small: []}], groups: [], lines: 8, windows: false, now: new Date().toISOString(), age_ms: 0});
    }
    if (url.pathname === '/api/talk/' + tid) {
      talks.push(performance.now());
      await talkHold();
      return json({available: false, turns: [], more: false});
    }
    if (url.pathname === '/api/act') return json(state);
    if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
    if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
    const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
    const kit = rel.startsWith('kit' + path.sep);
    const file = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
    if (!file.startsWith(kit ? KIT : WEB) || !fs.existsSync(file)) return route.fulfill({status: 404, body: ''});
    return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream', body: fs.readFileSync(file)});
  });
  const page = await context.newPage();
  const errors = []; page.on('pageerror', e => errors.push(String(e)));
  return {page, errors, talks};
}

// One load (the first or a reload): /api/talk is held until the pane was drawn again, then answered; the label must
// show at once, in the box on the page now.
async function loadAndCheck(page, tid, latch, load) {
  const box = `#live-dock [data-live-chat="${tid}"]`;
  latch.hold();
  await load();
  await page.waitForSelector(box, {timeout: 20000});
  // held: the pane was drawn without the label (orch has not said yet that it cannot read the conversation)
  assert.equal(await page.locator(`${box} .live-chat-src`).count(), 0, 'no label while orch still reads');
  // the pane is drawn again while the read is under way (the next state, a status change)
  await page.waitForFunction(() => window.__boxes.length >= 2, null, {timeout: 15000});
  const before = await page.evaluate(() => window.__boxes.length);
  const answered = await page.evaluate(() => performance.now());
  latch.release();
  // at once: well before the next state change could draw the pane again
  const seen = await page.waitForFunction(([s, n]) => {
    const b = document.querySelector(s);
    return b && b.querySelector('.live-chat-src') ? {box: b.__n, at: performance.now(), boxes: window.__boxes.length} : null;
  }, [box, before], {timeout: 2000, polling: 'raf'}).then(h => h.jsonValue()).catch(() => null);
  assert.ok(seen, 'the label shows as soon as /api/talk answered, without another state change');
  assert.equal(seen.boxes, before, 'the label came with the answer, not with a new redraw');
  assert.ok(seen.at - answered < 1500, `the label came ${Math.round(seen.at - answered)} ms after the answer`);
  assert.equal((await page.locator(`${box} .live-chat-src`).innerText()).includes(LABEL), true);
  await page.locator(`${box} [data-key="live-chat-open-term"]`).waitFor();
  // later redraws paint the label in their first paint: the page already has the answer (a new width draws the
  // panes again)
  await page.setViewportSize({width: 1920, height: 900});
  await page.waitForFunction(n => window.__boxes.length > n, before, {timeout: 15000});
  await page.setViewportSize({width: 1280, height: 800});
  const later = await page.evaluate(n => window.__boxes.slice(n), before);
  assert.ok(later.every(b => b.label), 'every later redraw has the label at once: ' + JSON.stringify(later));
}

test('Focus: "Summary from the ticket" shows as soon as /api/talk answered, also after a reload', {timeout: 180_000}, async () => {
  fs.mkdirSync(OUT, {recursive: true});
  const state = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  const tid = state.tickets[0].id;
  let open1 = () => {}, held = null;
  const latch = {
    hold() { held = new Promise(r => { open1 = r; }); },
    release() { open1(); },
  };
  const browser = await headless.launch(playwright().chromium);
  try {
    const {page, errors, talks} = await open(browser, tid, () => held);
    await loadAndCheck(page, tid, latch, () => page.goto(BASE + '/#tickets'));
    await page.screenshot({path: path.join(OUT, 'focus-summary-label-first.png')});
    const n = talks.length;
    await loadAndCheck(page, tid, latch, () => page.reload());
    assert.ok(talks.length > n, 'the reload read the conversation again');
    await page.screenshot({path: path.join(OUT, 'focus-summary-label-reload.png')});
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});
