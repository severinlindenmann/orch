// A settings-only add-on page (place = "settings", the Lessons view): no nav entry, opened from Settings › Add-ons,
// Edit opens the addon.prompt dialog, Save sends the add-on's verb with the new text, Delete is one click.
// Real dashboard web files in Chromium (own browser, mock keychain), every request answered in memory; the view is
// the contract example. usage: [PW_DIR=..] [SHOTS_DIR=..] node --test e2e/dash_lessons.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-lessons');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures', 'state-chat-settings.json');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const VIEW = path.join(__dirname, '..', 'contracts', 'examples', 'addon-view', 'valid-lessons-page.json');
const BASE = 'http://dash.test';
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};

test('Lessons: no nav entry, row in Settings, list page, Edit dialog, Delete', {timeout: 120_000}, async () => {
  const {chromium} = require(path.join(PW, 'playwright'));
  fs.mkdirSync(OUT, {recursive: true});
  const view = JSON.parse(fs.readFileSync(VIEW, 'utf8'));
  const state = JSON.parse(fs.readFileSync(FIX, 'utf8'));
  delete state._note; delete state.chat_activity; delete state.act_answer;
  const dash = {label: 'Lessons', icon: 'book', order: 50, place: 'settings', title: 'Lessons', subtitle: 'What your helpers learned.'};
  state.addons.push({name: 'lessons', dashboard: dash});
  state.settings.addons.push({name: 'lessons', label: 'Lessons', description: 'Keeps short notes the next helper should know.', active: true});
  const calls = [];
  let refuse = true;
  const browser = await headless.launch(chromium);
  try {
    const context = await browser.newContext({viewport: {width: 1280, height: 800}});
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
      if (url.origin !== BASE) return route.abort();
      if (url.pathname === '/api/state') return json(state);
      if (url.pathname === '/api/addon/lessons') return json({state: 'ok', view});
      if (url.pathname === '/api/act') {
        const body = route.request().postDataJSON(); calls.push(body);
        const a = body.args || {};
        if (a.addon === 'lessons' && a.verb === 'edit' && refuse) { refuse = false; return route.fulfill({status: 400, contentType: 'application/json', body: JSON.stringify({error: 'Write between 1 and 200 characters.'})}); }
        if (a.addon === 'lessons' && ['rm', 'use'].includes(a.verb)) for (const b of view.blocks) if (b.items) { b.items = b.items.filter(i => !JSON.stringify(i).includes(a.target)); b.count = b.items.length; }
        return json(state);
      }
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
    await page.goto(BASE + '/#settings/addons');
    // ORCH-4319: the add-on list (Marketplace) has one row per add-on; the row opens in place with Its settings
    await page.locator('[data-key="settings-row-open-lessons"]').waitFor();
    // D2 A (ORCH-2283): Lessons waits under the menu's More (closed here), so it shows only once More is opened
    assert.equal(await page.locator('#side-nav a, #side-addons a').filter({hasText: 'Lessons'}).count(), 0, 'Lessons is not under the closed More');
    await page.screenshot({path: path.join(OUT, 'lessons-settings-addons.png')});
    // D6 (ORCH-2315): the add-on's settings hold no "Open" row; the page is reached from the menu's More (D2 A)
    await page.locator('[data-key="settings-row-open-lessons"]').click();
    await page.locator('[data-key="settings-open-lessons"]').click();
    await page.locator('[data-key="settings-addon-detail"]').waitFor();
    assert.equal(await page.getByRole('link', {name: /^Open Lessons/}).count(), 0, 'the add-on settings still have an Open row');
    await page.locator('[data-key="nav-more"]').click();
    await page.locator('#side-addons a').filter({hasText: 'Lessons'}).click();
    await page.getByText('Run the web tests with npm run test:web').first().waitFor();
    // the page that is open always shows in the menu, marked, even under a closed More (D2 A)
    assert.equal(await page.locator('#side-addons a[aria-current="page"]').filter({hasText: 'Lessons'}).count(), 1, 'the open Lessons page is not marked in the menu');
    await page.screenshot({path: path.join(OUT, 'lessons-page.png')});
    // ORCH-4728: a suggested change waits on top with one button; the counts are one quiet line at the end
    for (const [w, h] of [[1920, 1080], [390, 844], [1280, 800]]) {
      await page.setViewportSize({width: w, height: h});
      await page.waitForTimeout(250);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `the page scrolls sideways at ${w}`);
      await page.screenshot({path: path.join(OUT, `lessons-suggested-${w}.png`), fullPage: true});
    }
    await page.getByText('Last 7 days: 3 new').waitFor();
    await page.getByRole('button', {name: 'Use it'}).click();
    await page.getByText('Offers go out with the logo').waitFor({state: 'detached'});
    assert.deepEqual(calls.at(-1), {op: 'addon.act', args: {addon: 'lessons', verb: 'use', target: 'l_s4t5u6'}});
    // only the row with a source ticket opens (the ticket link sits inside); a plain row shows Edit and Delete (#863)
    assert.equal(await page.locator('.acc summary').count(), 1, 'one row opens: the one with a ticket');
    assert.equal(await page.locator('.row-acts').count(), 1, 'the plain row shows its buttons');
    await page.locator('.acc summary').first().click();
    await page.screenshot({path: path.join(OUT, 'lessons-page-open.png')});
    await page.getByRole('button', {name: 'Edit'}).first().click();
    const dlg = page.locator('dialog[open]');
    await dlg.waitFor();
    const input = dlg.locator('textarea');
    assert.match(await input.inputValue(), /^Run the web tests/);
    await input.fill('');
    assert.equal(await dlg.getByRole('button', {name: 'Save'}).isDisabled(), true);
    await input.fill('x'.repeat(201));
    assert.equal(await dlg.getByRole('button', {name: 'Save'}).isDisabled(), true);
    await input.fill('Run the web tests with npm run test:web.');
    await page.waitForTimeout(250);
    await page.screenshot({path: path.join(OUT, 'lessons-edit-dialog.png')});
    await dlg.getByRole('button', {name: 'Save'}).click();
    await dlg.getByText('Write between 1 and 200 characters.').waitFor();   // the add-on's refusal stays in the dialog
    await dlg.getByRole('button', {name: 'Save'}).click();
    await page.locator('dialog[open]').waitFor({state: 'detached'});
    assert.deepEqual(calls.filter(c => c.args.verb === 'edit').at(-1), {op: 'addon.act', args: {addon: 'lessons', verb: 'edit', target: 'l_k2m9q4', value: 'Run the web tests with npm run test:web.'}});
    if (!(await page.getByRole('button', {name: 'Delete'}).first().isVisible())) await page.locator('.acc summary').first().click();
    await page.getByRole('button', {name: 'Delete'}).first().click();
    await page.waitForFunction(() => document.querySelectorAll('[data-addon-prompt]').length === 1);
    assert.deepEqual(calls.at(-1).args, {addon: 'lessons', verb: 'rm', target: 'l_k2m9q4'});
    assert.deepEqual(errors, []);
  } finally { await browser.close(); }
});
