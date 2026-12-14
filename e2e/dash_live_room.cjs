// ORCH-2480: the room for the Live bar is kept once under a page, not twice. With the Live layer on, the shell keeps
// it (body[data-live-layer] .shell-body, --live-pad); the master's own page padding for the bar (body[data-live-bar]
// .page) came on top, so a page whose content ends above the bar still scrolled by about 72 px. Real dashboard web
// files in Chromium (own browser, mock keychain), every request answered in memory, Focus on with no helper.
// At 1440 with Focus open on the right (40 %) and at phone width (390, the Live tab tapped: ORCH-3733): a page that
// fits above the bar has no vertical scroll, and a long page ends with its normal gap above the bar (never under it,
// never twice the room).
// usage: [PW_DIR=..] [SHOTS_DIR=..] node --test e2e/dash_live_room.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-live-room');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const FOCUS = {name: 'focus', label: 'Focus', icon: 'target', active: true, removable: true, shipped: false,
  description: 'A live page for one ticket.', page: {path: '/', label: 'Open Focus', live_session: true},
  dashboard: {label: 'Focus', icon: 'target', order: 20}};

function playwright() {
  try { return require(path.join(PW, 'playwright')); } catch (e) { /* the global install */ }
  return require(path.join(require('node:child_process').execFileSync('npm', ['root', '-g'], {encoding: 'utf8'}).trim(), 'playwright'));
}

async function open(browser, {width, height, mode, sessions = [], late = 0, hash = '#tickets'}) {
  const state = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete state._note; delete state.chat_activity; delete state.act_answer;
  state.addons.push(FOCUS);
  state.settings.addons.push(FOCUS);
  const phone = width < 500;
  const context = await browser.newContext({viewport: {width, height}, colorScheme: 'dark', isMobile: phone, hasTouch: phone});
  await context.addInitScript(([mode, width]) => {
    const v = JSON.stringify({mode, last: mode, width, panes: []});
    try { localStorage.setItem('orch.live.layer', v); for (const ws of ['Pilatus', 'pilatus']) localStorage.setItem('orch.live.layer.' + ws, v); } catch (e) { /* none */ }
  }, [mode, Math.round(width * 0.4)]);
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
    if (url.origin !== BASE) return route.abort();
    if (url.pathname === '/api/state') return json(state);
    if (url.pathname === '/api/sessions') {
      if (late) await new Promise(r => setTimeout(r, late));  // the list arrives after the page is drawn (ORCH-4100)
      return json({sessions, lines: 8, age_ms: 0});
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
  await page.goto(BASE + '/' + hash);
  await page.waitForFunction(() => document.body.dataset.liveLayer && document.body.dataset.liveBar, null, {timeout: 20000});
  // ORCH-3733: a phone has one bottom bar; the Live bar stands above the tabs once its tab is tapped
  if (await page.evaluate(() => document.body.dataset.liveTab === 'shut')) await page.click('#tabbar [data-tab="live"]');
  await page.waitForSelector('#live-bar', {timeout: 10000});
  return {context, page, errors};
}

// Puts a page in the shell whose one card ends 40 px above the Live bar (more than the page's own 32 px bottom gap),
// as a page that just fits, then reads what scrolls.
const shortPage = page => page.evaluate(async () => {
  const main = document.querySelector('.shell-body>.page');
  const card = Object.assign(document.createElement('section'), {className: 'card pad', textContent: 'A page that ends just above the Live bar'});
  main.replaceChildren(card);
  scrollTo(0, 0);
  const bar = document.getElementById('live-bar').getBoundingClientRect().top;
  card.style.height = Math.floor(bar - card.getBoundingClientRect().top - 40) + 'px';
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  return {scroll: document.scrollingElement.scrollHeight - document.scrollingElement.clientHeight};
});
// A long page scrolled to its end: the room between its last card and the top of the Live bar.
const longPageGap = page => page.evaluate(async () => {
  const main = document.querySelector('.shell-body>.page');
  main.replaceChildren(...Array.from({length: 30}, (_, i) => Object.assign(document.createElement('section'), {className: 'card pad', textContent: 'Card ' + (i + 1)})));
  scrollTo(0, 1e6);
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const last = main.lastElementChild.getBoundingClientRect().bottom, bar = document.getElementById('live-bar').getBoundingClientRect().top;
  const pad = parseFloat(getComputedStyle(main).paddingBottom);
  return {gap: Math.round(bar - last), pad};
});

for (const size of [{name: '1440, Focus open on the right (40 %)', width: 1440, height: 900, mode: 'right', shot: 'live-room-1440-right'},
  {name: '390, phone', width: 390, height: 844, mode: 'bar', shot: 'live-room-390'}]) {
  test(`Live bar room is kept once: ${size.name}`, {timeout: 120_000}, async () => {
    fs.mkdirSync(OUT, {recursive: true});
    const browser = await headless.launch(playwright().chromium);
    try {
      const {page, errors} = await open(browser, size);
      await page.evaluate(() => scrollTo(0, 1e6));
      await page.screenshot({path: path.join(OUT, size.shot + '-tickets-end.png')});
      const short = await shortPage(page);
      await page.screenshot({path: path.join(OUT, size.shot + '-short.png')});
      assert.equal(short.scroll, 0, `a page that ends above the Live bar does not scroll (it scrolled ${short.scroll} px)`);
      const long = await longPageGap(page);
      await page.screenshot({path: path.join(OUT, size.shot + '-end.png')});
      assert.ok(long.gap >= 0, `the end of a long page sits above the Live bar, not under it (gap ${long.gap} px)`);
      // the page's own bottom gap only: at most its padding (on a phone the tab bar's room is in it too)
      assert.ok(long.gap <= long.pad, `the end of a long page keeps its normal gap above the bar (${long.gap} px > ${long.pad} px padding)`);
      // before ORCH-2480 the page kept the bar's room itself too: 48 + 24 px at a desk, 44 + 48 + 40 px on a phone
      assert.ok(long.pad < (size.width < 500 ? 44 + 48 + 40 : 48 + 24), `the page does not keep the bar's room itself (${long.pad} px)`);
      assert.deepEqual(errors, []);
    } finally { await browser.close(); }
  });
}

// ORCH-4100 (e2e round 11): the All add-ons page said 'Nobody working now' on the Live tile while the menu's Live row
// said '46 working'. The page was drawn before the Live bar's list arrived and only the menu followed the list. Here the
// list comes 1.5 s late: once the menu says 3 working, the tile says the same.
test('All add-ons: the Live tile says the same working number as the menu', {timeout: 120_000}, async () => {
  fs.mkdirSync(OUT, {recursive: true});
  const browser = await headless.launch(playwright().chromium);
  try {
    const sessions = ['a', 'b', 'c', 'd'].map((id, i) => ({id, key: 'PIL-' + (i + 1), title: 'Ticket ' + id, status: i < 3 ? 'working' : 'idle', word: 'Working', agent: 'claude'}));
    const {page, errors} = await open(browser, {width: 1280, height: 900, mode: 'bar', sessions, late: 1500, hash: '#addons'});
    const tile = page.locator('[data-key="addons-tile-focus"] [data-key="addons-live-line"]');
    await tile.waitFor({timeout: 20000});
    await page.waitForFunction(() => document.querySelector('#side-nav [data-key="nav-live-working"]')?.textContent === '3 working', null, {timeout: 20000});
    await page.screenshot({path: path.join(OUT, 'live-room-addons-1280.png')});
    assert.equal(await tile.innerText(), '3 working', 'the Live tile says the same number as the menu');
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});
