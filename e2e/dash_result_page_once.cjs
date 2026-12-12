// ORCH-3940: a ticket in Review whose result is a web page (an .html file in its artifacts folder). The Overview shows
// the page in a frame; the page must load it once and keep it while the ticket changes around it (new history lines,
// a new step, a new summary). A report showed the frame loading again every 15 to 30 s. The summary that names the
// file links to it. Real dashboard web files in Chromium (own browser, mock keychain), every request answered in memory.
// usage: [PW_DIR=..] node --test e2e/dash_result_page_once.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};
const PAGE = 'overview-2026-12-11.html';

function ticket(round) {
  const history = [{at: '2026-12-11T08:20:00Z', by: 'agent:claude', text: 'Added file ' + PAGE}];
  for (let i = 0; i < round; i++) history.push({at: `2026-12-11T08:2${Math.min(i, 9)}:30Z`, by: 'agent:claude', text: 'Note ' + i});
  const checklist = [{id: 'c1', text: 'Make the overview page', done: true,
    evidence: [{type: 'file', ref: `.orch/tickets/t_page01/evidence/${PAGE}`, source: `.orch/tickets/t_page01/artifacts/${PAGE}`, text: '18 KB', summary: 'Overview page', by: 'agent:claude', at: '2026-12-11T08:24:06Z'}]}];
  for (let i = 0; i < round; i++) checklist.push({id: 'c' + (i + 2), text: 'Step ' + i, done: i % 2 === 0});
  return {id: 't_page01', key: 'PIL-90', title: 'Overview of the speed work', status: 'review', created_at: '2026-12-10T07:00:00Z',
    updated_at: `2026-12-11T08:${String(30 + round).padStart(2, '0')}:00Z`, checklist, children: [], parent: null, questions: [], refs: [], history,
    summary: `Overview page added (${PAGE}): what was checked and not.` + (round ? ' Round ' + round + '.' : '')};
}

test('a web page result loads once while the ticket changes, and the summary links it', {timeout: 120_000}, async () => {
  const {chromium} = require(path.join(PW, 'playwright'));
  const base = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete base._note; delete base.chat_activity; delete base.act_answer;
  let round = 0;
  const views = [];
  const browser = await headless.launch(chromium);
  try {
    const context = await browser.newContext({viewport: {width: 1280, height: 900}});
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
      if (url.origin !== BASE) return route.abort();
      if (url.pathname === '/api/state') return json({...base, rev: 'r' + round, tickets: [ticket(round), ...base.tickets]});
      if (url.pathname === '/api/artifacts/t_page01') return json({files: [{name: PAGE, size: 18000, mtime: '2026-12-11T08:24:02Z'}]});
      if (url.pathname.startsWith('/view/')) {
        views.push(url.pathname);
        return route.fulfill({status: 200, contentType: 'text/html', body: '<!doctype html><h1>Overview</h1>'});
      }
      if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
      if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
      const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
      const kit = rel.startsWith('kit' + path.sep);
      const file = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
      if (!file.startsWith(kit ? KIT : WEB) || !fs.existsSync(file)) return route.fulfill({status: 404, body: ''});
      return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream',
        headers: {'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self'; frame-src 'self'"}, body: fs.readFileSync(file)});
    });
    const page = await context.newPage();
    const errors = []; page.on('pageerror', e => errors.push(String(e)));
    await page.goto(BASE + '/#ticket/t_page01');
    await page.waitForSelector('iframe.preview-live', {timeout: 15_000});
    await page.waitForTimeout(1500);
    const first = views.length;
    assert.ok(first >= 1, 'the page is shown in a frame');
    // the ticket changes: new history lines, steps and summary words, each read as a new state
    for (round = 1; round <= 6; round++) {
      await page.evaluate(() => window.dispatchEvent(new Event('focus')));
      await page.evaluate(() => typeof refresh === 'function' ? refresh() : fetch('/api/state').then(r => r.json()).then(s => accept(s)));
      await page.waitForTimeout(700);
    }
    assert.ok(await page.locator('text=Round 6.').count() > 0, 'the newest state is drawn');
    assert.equal(views.length, first, 'the frame is not loaded again: ' + JSON.stringify(views));
    const link = page.locator(`[data-key="summary"] a[data-key="file-link-${PAGE}"]`);
    assert.equal(await link.count(), 1, 'the file name in the summary is a link');
    assert.deepEqual(errors, []);
    if (process.env.SHOTS_DIR) {  // pictures of the summary for the pull request (ORCH-3940), at three widths
      fs.mkdirSync(process.env.SHOTS_DIR, {recursive: true});
      for (const [w, hgt] of [[1280, 900], [1920, 1080], [390, 844]]) {
        await page.setViewportSize({width: w, height: hgt});
        await page.waitForTimeout(400);
        await page.locator('[data-key="summary"]').scrollIntoViewIfNeeded();
        await page.screenshot({path: path.join(process.env.SHOTS_DIR, `summary-${w}.png`)});
      }
    }
  } finally {
    await browser.close();
  }
});
