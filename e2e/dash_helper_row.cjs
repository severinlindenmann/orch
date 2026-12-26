// ORCH-5783: the row of a working helper on the ticket page. On a phone, with Live on, the helper's words stood in
// seven lines of up to six letters beside Working, Watch live and Stop. Now the words take the full width and the
// buttons stand under them; on a computer the row is one line, as before.
// Real dashboard web files in Chromium (own browser, mock keychain), every request answered in memory.
// usage: [PW_DIR=..] [SHOTS_DIR=..] node --test e2e/dash_helper_row.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-helper-row');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const TICKET = 't_6cbxce';

function state(live) {
  const s = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete s._note; delete s.chat_activity; delete s.act_answer;
  const at = new Date().toISOString();
  // a background helper (no screen of its own), the one the row is drawn for
  s.runs = {[TICKET]: {running: true, claim: {agent: 'standin', mode: 'oneshot', started: at}, helper: {state: 'working'}}};
  if (live) s.addons.push({name: 'focus', label: 'Live', page: {path: '', live_session: true}, dashboard: {label: 'Live'}});
  return s;
}

async function withRow(width, live, fn) {
  const {chromium} = require(path.join(PW, 'playwright'));
  fs.mkdirSync(OUT, {recursive: true});
  const s = state(live);
  const browser = await headless.launch(chromium);
  try {
    const context = await browser.newContext({viewport: {width, height: width <= 390 ? 844 : 900}});
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== BASE) return route.abort();
      if (url.pathname === '/api/state') return route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(s)});
      if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
      if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
      const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
      const kit = rel.startsWith('kit' + path.sep);
      const file = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
      if (!file.startsWith(kit ? KIT : WEB) || !fs.existsSync(file)) return route.fulfill({status: 404, body: ''});
      return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream',
        headers: {'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self'"}, body: fs.readFileSync(file)});
    });
    const page = await context.newPage();
    const errors = []; page.on('pageerror', e => errors.push(String(e)));
    await page.goto(BASE + '/#ticket/' + TICKET);
    await page.locator('[data-key="agent-bar"] [data-key="ticket-stop"]').waitFor();
    await page.locator('[data-key="agent-bar"]').scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    const look = await page.evaluate(() => {
      const bar = document.querySelector('[data-key="agent-bar"]'), words = bar.querySelector('.ab-text');
      const box = n => { const r = n.getBoundingClientRect(); return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width}; };
      // a word is cut when its letters stand on more than one line
      const cut = [], walk = document.createTreeWalker(words, NodeFilter.SHOW_TEXT);
      for (let n; (n = walk.nextNode());) for (const m of n.data.matchAll(/\S+/g)) {
        const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
        if (new Set([...r.getClientRects()].map(c => Math.round(c.top))).size > 1) cut.push(m[0]);
      }
      return {text: words.textContent, bar: box(bar), words: box(words), cut, stop: box(bar.querySelector('[data-key="ticket-stop"]')),
        watch: bar.querySelector('[data-key="watch-live"]') ? box(bar.querySelector('[data-key="watch-live"]')) : null,
        wide: document.documentElement.scrollWidth > window.innerWidth + 1};
    });
    await page.screenshot({path: path.join(OUT, `helper-row-${live ? 'live' : 'no-live'}-${width}.png`)});
    assert.deepEqual(errors, []);
    assert.equal(look.wide, false, 'no sideways scroll');
    assert.deepEqual(look.cut, [], 'no word is cut in two');
    assert.equal(Boolean(look.watch), live, 'Watch live only with Live on');
    fn(look);
  } finally { await browser.close(); }
}

for (const width of [390, 320]) for (const live of [true, false]) {
  test(`phone ${width}, Live ${live ? 'on' : 'off'}: the words take the full width, the buttons stand under them`, {timeout: 60_000}, () =>
    withRow(width, live, look => {
      assert.ok(look.words.width >= look.bar.width - 70, `the words are ${look.words.width} of ${look.bar.width} px wide`);
      for (const b of [look.stop, look.watch].filter(Boolean)) {
        assert.ok(b.top >= look.words.bottom, 'the button stands under the words');
        assert.ok(b.right <= look.bar.right && b.left >= look.bar.left, 'the button stays inside the row');
      }
    }));
}

for (const width of [1280, 1920]) {
  test(`computer ${width}: words and buttons on one line, as before`, {timeout: 60_000}, () =>
    withRow(width, true, look => {
      for (const b of [look.stop, look.watch]) assert.ok(b.top < look.words.bottom && b.bottom > look.words.top && b.left >= look.words.right, 'beside the words');
    }));
}
