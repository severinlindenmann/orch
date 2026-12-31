// Sync card (Settings › General) and the sync rows on Home › Needs you, in Chromium with the real dashboard web files
// (mockup: draft sync-card.html, Variant A). No server: every request is answered from the screenshot fixture
// (workspace-addons/dashboard/tests/fixtures/state-chat-settings.json), and /api/act plays the sync add-on's answers
// (`orch sync act set|now|check|use-public -- <target>`) and GET /api/addon-read the status, from a small in-memory state.
// Flow: open Settings, see the card, pick "On this computer only", the review line, Save, the status line. Then
// screenshots of the card (synced, paused + public warning, add-on off), the Needs rows and the sign step at 1440 and
// 390 px, with no sideways scroll.
// usage: [PW_DIR=<node_modules holding playwright>] [SHOTS_DIR=<folder>] node --test e2e/dash_sync_card.cjs
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)

const PW = process.env.PW_DIR || path.join(os.homedir(), 'orch-dev', 'e2e', 'dashboard', 'node_modules');
const OUT = process.env.SHOTS_DIR || path.join(os.tmpdir(), 'dash-sync-card');
const DASH = path.join(__dirname, '..', 'workspace-addons', 'dashboard');
const WEB = path.join(DASH, 'src', 'orch_dashboard', 'web');
const FIX = path.join(DASH, 'tests', 'fixtures');
const KIT = path.join(__dirname, '..', 'workspace', 'src', 'orch_ui', 'static');
const BASE = 'http://dash.test';
const CSP = "default-src 'self'; img-src 'self' data:; style-src 'self'";
const TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.json': 'application/json'};

function fixture() {
  const state = JSON.parse(fs.readFileSync(path.join(FIX, 'state-chat-settings.json'), 'utf8'));
  delete state._note; delete state.chat_activity; delete state.act_answer;
  return state;
}

// `orch sync act <verb> --proof-target`: what each signed click signs, as the add-on answers it
const REVIEWS = {
  'use-public': sync => ({target: 'sync:use-public:' + 'd'.repeat(64), review: {title: 'Use a public location?', body: 'Anyone who knows the address can read your tickets.', value: sync.public}}),
  'set': (sync, args) => ({target: 'sync:set-remote:' + 'c'.repeat(64), review: {title: 'Sync to this address?', body: `Your tickets and their files are copied there every ${args.value} minutes.`, value: args.target}}),
  'keep-theirs': () => ({target: 'sync:keep-theirs:' + 'e'.repeat(64), review: {title: 'Keep the other computer’s version of “Close March books”?', body: 'The change made here is set aside.',
    here: 'due: 2026-03-31; note: (none); updated_at: 2026-11-11T10:02:00Z', there: 'due: (none); note: Include the bank fees from the March statement; updated_at: 2026-11-11T10:09:00Z'}}),
};

// ORCH-3868: what the sync add-on's Needs rows carry since then: Look again on every pause row, and a row for a storage
// problem waiting does not fix (here: the sign-in), with Look again and Not now
const LOOK = {label: 'Look again', verb: 'look-again', target: 'sync'};
function withLookAgain(state) {
  for (const row of state.needs) if (/^sync:(paused|secret):/.test(row.id)) row.actions = [...(row.actions || []), LOOK];
  state.needs.push({id: 'sync:storage:auth', source: 'sync', kind: 'sync:storage', ticket: null, title: 'Backup', tone: 'needs-you',
    since: '2026-11-11T10:12:00Z', cli: 'orch sync look-again',
    text: 'Backup can\u2019t send your copy: your storage did not accept the sign-in. Sign in to it with git on this computer (or renew the token), then press Look again.',
    actions: [LOOK, {label: 'Not now', later: true}]});
  return state;
}

// The encrypted copy (ORCH-5201) as its card reads it, and the code only its own route gives
const COPY = {on: true, folder: '/Users/mia/Cloud', place: 'iCloud Drive', shown: 'copied', last_ok: '2026-11-11T08:12:00Z', files: 1284, bytes: 312e6, left_out: 0, code_seen: true};
const COPY_OFF = {on: false, folder: null, place: null, shown: 'off', last_ok: null, code_seen: false};
const COPY_CODE = 'K7QM-2XVD-R4TN-6HPB-WZ3J-5CYF-LG7A-M2QE';

// The sync add-on as the dashboard sees it: one in-memory status, changed only by the person's clicks.
function fakeSync(start) {
  const sync = {mode: 'off', remote: null, interval: 15, shown: 'off', last_ok: null, last_try: null, last_error: null, paused_needs: 0,
    not_synced: [], public: null, remote_allowed: true, running: true, ...start};
  const calls = [];
  const answer = (op, args, state) => {
    calls.push({op, args});
    if (op === 'addon.set') { state.settings.addons.find(a => a.name === args.name).active = args.on; return null; }
    if ((op !== 'addon.act' && op !== 'addon.read') || args.addon !== 'sync') return null;
    // the review phase of a signed click: the add-on's {target, review}; nothing changes
    if (args.review) return REVIEWS[args.verb] ? REVIEWS[args.verb](sync, args) : null;
    if (args.verb === 'status') return {...sync};
    if (args.verb === 'check') return {ok: /^https:\/\/files\./.test(args.target)};
    if (args.verb === 'set') {
      if (args.target === 'off' || args.target === 'local') Object.assign(sync, {mode: args.target, remote: null, public: null, shown: args.target === 'off' ? 'off' : 'never'});
      else Object.assign(sync, {mode: 'remote', remote: args.target, interval: Number(args.value), shown: 'never'});
      return {mode: sync.mode, text: 'Saved.'};
    }
    if (args.verb === 'copy-places') return {places: [{name: 'iCloud Drive', folder: '/Users/mia/Cloud', kind: 'cloud'}, {name: 'OneDrive', folder: '/Users/mia/OneDrive', kind: 'cloud'}, {name: 'Backup', folder: '/Volumes/Backup', kind: 'disk'}], example: '/Users/mia/Documents/Copies'};
    if (args.verb === 'copy-on') { sync.copy = {...COPY, shown: 'copying', last_ok: null, code_seen: false}; return {copy: sync.copy}; }
    if (args.verb === 'copy-written') { sync.copy = {...sync.copy, code_seen: true}; return {copy: sync.copy}; }
    if (args.verb === 'look-again') return {paused: false, last_error: 'auth', text: 'Still needs you.'};  // ORCH-3868
    if (args.verb === 'now') {
      if (sync.shown === 'paused') return {still_paused: sync.paused_needs, text: `Still paused: ${sync.paused_needs} things need you`};
      if (sync.public) return {choose_first: true, text: 'Not synced: choose a location above first'};
      Object.assign(sync, {shown: 'synced', last_ok: '2026-11-11T13:04:00'});
      return {text: 'Synced.'};
    }
    if (args.verb === 'use-public') { Object.assign(sync, {mode: 'remote', remote: sync.public, public: null}); return {mode: 'remote'}; }
    return {text: 'Done.'};
  };
  return {sync, calls, answer};
}

async function serve(context, state, fake) {
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    const json = body => route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify(body)});
    if (url.origin !== BASE) return route.abort();
    if (url.pathname === '/api/state') return json(state);
    if (url.pathname === '/api/addon-read') {  // the card's status: a GET read, never a click (ORCH-413)
      const a = fake.answer('addon.read', {addon: url.searchParams.get('addon'), verb: url.searchParams.get('verb')}, state);
      return a ? json(a) : route.fulfill({status: 400, contentType: 'text/plain', body: 'That cannot be read here.'});
    }
    if (url.pathname === '/api/act') {
      const body = route.request().postDataJSON();
      const a = fake.answer(body.op, body.args || {}, state);
      return json(a ? {...state, act_answer: {addon: 'sync', answer: a}} : state);
    }
    if (url.pathname === '/api/copy-code') return json({value: COPY_CODE});
    if (url.pathname === '/api/events') return route.fulfill({status: 204, body: ''});
    if (url.pathname.startsWith('/api/')) return route.fulfill({status: 404, body: ''});
    const rel = url.pathname === '/' ? 'index.html' : path.normalize(url.pathname).replace(/^[/\\]+/, '');
    const kit = rel.startsWith('kit' + path.sep);
    const file = kit ? path.join(KIT, rel.slice(4)) : path.join(WEB, rel);
    if (!file.startsWith(kit ? KIT : WEB) || !fs.existsSync(file)) return route.fulfill({status: 404, body: ''});
    return route.fulfill({status: 200, contentType: TYPES[path.extname(file)] || 'application/octet-stream',
      headers: {'Content-Security-Policy': CSP}, body: fs.readFileSync(file)});
  });
}

async function open(browser, width, start, mutate = s => s) {
  const context = await browser.newContext({viewport: {width, height: 900}, colorScheme: 'dark', timezoneId: 'UTC'});
  const state = mutate(fixture()), fake = fakeSync(start);
  await serve(context, state, fake);
  const page = await context.newPage();
  // A fixed clock (issue 1421, like 4deb7848): the fixture's syncs are on 11 Nov, so the page sees noon that day and
  // "Last backup today 10:15" holds whatever day CI runs. Timers keep running.
  await page.clock.setFixedTime(new Date('2026-11-11T12:00:00Z'));
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  // W-058d, W-059 (owner 28 Nov): the choice is edited on the add-on's own Settings page, nowhere else
  await page.goto(BASE + '/#settings/addons/sync');
  return {context, page, fake, state, errors};
}
const noSideways = page => page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1);

test('Sync card: open Backup settings, pick On this computer only, review, Save, status line; screenshots', {timeout: 180_000}, async () => {
  const {chromium} = require(path.join(PW, 'playwright'));
  fs.mkdirSync(OUT, {recursive: true});
  const browser = await headless.launch(chromium);
  try {
    // 1. the flow (1440)
    {
      const {context, page, fake, errors} = await open(browser, 1440, {});
      const card = page.locator('#sync-card');
      await card.waitFor();
      await assert.doesNotReject(card.getByText('Where to keep a copy').waitFor());
      await page.locator('[data-key="sync-where-row-local"]').click();
      const review = page.locator('[data-key="sync-review"]');
      await review.waitFor();
      assert.equal((await review.locator('p').textContent()).trim(), 'Backup will keep a copy on this computer only.');
      await shot(page, card, 'flow-review-1440');
      await review.getByRole('button', {name: 'Save'}).click();
      await page.locator('[data-key="sync-status"]').filter({hasText: 'No backup yet'}).waitFor();
      assert.equal(await review.count(), 0, 'the review line is gone after Save');
      assert.deepEqual(fake.calls.filter(c => c.args.verb === 'set').map(c => c.args), [{addon: 'sync', verb: 'set', target: 'local'}]);
      assert.ok(fake.calls.some(c => c.op === 'addon.read') && !fake.calls.some(c => c.op === 'addon.act' && c.args.verb === 'status'), 'the status is only ever read, never clicked');
      assert.equal(await page.locator('#orch-signin').count(), 0, 'no sign-in banner');
      await shot(page, card, 'flow-saved-1440');
      assert.deepEqual(errors, []);
      await context.close();
    }
    for (const width of [1280, 390]) {
      // 1b. ORCH-5699: turned on, no place picked: nothing on the page says that Backup is on or that a copy is kept
      const {context, page, errors} = await open(browser, width, {});
      await page.locator('[data-key="sync-line"]').filter({hasText: 'Backup is off: no copy is kept.'}).waitFor();
      const row = page.locator('[data-key="addon-detail-switch"]');
      await row.getByText('No copy is kept. Choose below where to keep one.').waitFor();
      assert.doesNotMatch(await page.locator('[data-key="settings-addon-detail"]').innerText(), /(Backup|Sync) is on|Keeps a copy/);  // the sample data calls it Sync
      await shot(page, page.locator('[data-key="settings-addon-detail"]'), `no-place-${width}`);
      assert.equal(await noSideways(page), true, `no-place-${width}: no sideways scroll`);
      assert.deepEqual(errors, []);
      await context.close();
    }
    for (const width of [1440, 390]) {
      // 2. synced, remote (Variant A)
      {
        const {context, page, errors} = await open(browser, width, {mode: 'remote', remote: 'https://files.example.org/mia/month-end', shown: 'synced',
          last_ok: '2026-11-11T10:15:00', not_synced: [{name: 'scans-march.zip', why: 'too big, stays on this computer'}, {name: 'payroll-access.txt', why: 'may contain a password or access key'}]});
        const card = page.locator('#sync-card');
        await page.locator('[data-key="sync-status"]').filter({hasText: 'Last backup today 10:15'}).waitFor();
        await page.locator('[data-key="sync-skipped"]').waitFor();   // "2 files not backed up"; the list under it is always shown
        await page.locator('#sync-details').getByText('Not backed up: scans-march.zip').waitFor();
        await page.locator('[data-key="sync-check"]').click();
        await page.locator('[data-key="sync-check-res"]').filter({hasText: 'Connection works'}).waitFor();
        await shot(page, card, `A-${width}`);
        assert.equal(await noSideways(page), true, `A-${width}: no sideways scroll`);
        assert.deepEqual(errors, []);
        await context.close();
      }
      // 3. paused + public warning: Sync now is secondary and says what still needs the person
      {
        const {context, page, errors} = await open(browser, width, {mode: 'remote', remote: 'https://files.example.org/mia/month-end', shown: 'paused',
          paused_needs: 3, last_error: 'Not synced: tickets/t_q3x8k1.json: conflict', last_try: '2026-11-11T10:12:00', public: 'https://github.com/mia/orch'});
        const card = page.locator('#sync-card');
        const warn = page.locator('[data-key="sync-public"]');
        await warn.waitFor();
        assert.equal((await warn.locator('p').textContent()).trim(), 'This backup address is public. Anyone can read your tickets.');
        const now = page.locator('[data-key="sync-now"]');
        assert.match(await now.getAttribute('class'), /ghost/);
        await now.click();
        await page.locator('[data-key="sync-note"]').filter({hasText: 'Still paused: 3 things need you'}).waitFor();
        assert.equal((await page.locator('[data-key="sync-status"]').textContent()).trim(), 'Paused, review below');
        await shot(page, card, `A-paused-public-${width}`);
        await warn.getByRole('button', {name: 'Use public location'}).click();
        const dialog = page.locator('dialog.confirm-step');
        await dialog.waitFor();
        await page.waitForTimeout(300);  // the 200 ms open animation (kit/motion.css) has ended
        assert.match(await dialog.textContent(), /Use a public location\?.*https:\/\/github\.com\/mia\/orch.*Anyone who knows the address can read your tickets\..*You confirm this as me\./);
        assert.equal((await dialog.locator('[data-key="confirm-value"]').textContent()).trim(), 'https://github.com/mia/orch');
        await page.screenshot({path: path.join(OUT, `sign-public-${width}.png`)});
        await page.keyboard.press('Escape');
        assert.equal(await noSideways(page), true, `paused-${width}: no sideways scroll`);
        assert.deepEqual(errors, []);
        await context.close();
      }
    }
    // 4. add-on off: one switch row; the switch opens the add-on review, then the card
    {
      const {context, page, fake, errors} = await open(browser, 720, {}, s => { s.settings.addons.find(a => a.name === 'sync').active = false; return s; });
      // off: the add-on's Settings page shows its one switch row and no card; turning it on brings the card
      const row = page.locator('[data-key="addon-detail-switch"]');
      await row.waitFor();
      assert.equal(await page.locator('#sync-card').count(), 0, 'no choice to edit while the add-on is off');
      await shot(page, row, 'off-720');
      await page.locator('[data-key="settings-switch-sync"]').click();
      const confirm = page.locator('dialog[open]');
      await confirm.getByRole('button', {name: 'Turn on'}).click();
      await page.locator('[data-key="sync-review"]').filter({hasText: 'Backup will keep a copy on this computer only.'}).waitFor();
      assert.deepEqual(fake.calls.find(c => c.op === 'addon.set').args, {name: 'sync', on: true});
      await shot(page, page.locator('#sync-card'), 'turned-on-720');
      assert.deepEqual(errors, []);
      await context.close();
    }
    // 5. Home: the sync rows (each pause with Look again, ORCH-3868), the sign step of Keep theirs, Look again
    for (const width of [1280, 1920, 390]) {
      const {context, page, fake, errors} = await open(browser, width, {}, withLookAgain);
      await page.goto(BASE + '/#home');
      const rows = page.locator('main .home-need.need-acts');
      await rows.first().waitFor();
      assert.equal(await rows.count(), 4);
      assert.equal(await rows.nth(0).getByRole('button', {name: 'Look again'}).count(), 1);
      assert.deepEqual((await rows.locator('.sig').allTextContents()).map(t => t.trim()), ['Needs your OK', 'Needs your OK', 'Needs your OK']);
      await page.locator('main').screenshot({path: path.join(OUT, `needs-${width}.png`)});
      await rows.nth(0).getByRole('button', {name: 'Keep theirs'}).click();
      const dialog = page.locator('dialog.confirm-step');
      await dialog.waitFor();
      await page.waitForTimeout(300);  // the 200 ms open animation (kit/motion.css) has ended
      assert.match(await dialog.textContent(), /Here:.*Other computer:.*You confirm this as me\./);
      await page.screenshot({path: path.join(OUT, `sign-keep-theirs-${width}.png`)});
      await dialog.getByRole('button', {name: 'Confirm'}).click();
      await page.waitForFunction(() => !document.querySelector('dialog.confirm-step'));
      assert.deepEqual(fake.calls.slice(-2), [
        {op: 'addon.act', args: {addon: 'sync', verb: 'keep-theirs', target: 'tickets/t_q3x8k1.json', review: true}},
        {op: 'addon.act', args: {addon: 'sync', verb: 'keep-theirs', target: 'tickets/t_q3x8k1.json', sign: true, seen: 'sync:keep-theirs:' + 'e'.repeat(64)}}]);
      // Look again runs at once: it decides nothing, so no confirm step
      const storage = rows.filter({hasText: 'did not accept the sign-in'});
      await storage.getByRole('button', {name: 'Look again'}).click();
      await page.waitForFunction(() => document.body.textContent.includes('Done.'));
      assert.deepEqual(fake.calls.at(-1), {op: 'addon.act', args: {addon: 'sync', verb: 'look-again', target: 'sync'}});
      assert.equal(await noSideways(page), true, `needs-${width}: no sideways scroll`);
      assert.deepEqual(errors, []);
      await context.close();
    }
  } finally { await browser.close(); }
});

test('Encrypted copy: every state at 1280, 1920 and 390, and the code only while its window is open', {timeout: 180_000}, async () => {
  const {chromium} = require(path.join(PW, 'playwright'));
  fs.mkdirSync(OUT, {recursive: true});
  const browser = await headless.launch(chromium);
  const problem = 'The folder is not there. Connect the disk or the cloud drive, then try again.';
  try {
    await Promise.all([1280, 1920, 390].map(async width => {
      const pic = async (page, name) => {
        assert.equal(await noSideways(page), true, `${name}-${width}: no sideways scroll`);
        await page.screenshot({path: path.join(OUT, `copy-${name}-${width}.png`)});
      };
      {
        const {context, page, errors} = await open(browser, width, {copy: COPY_OFF});
        const key = k => page.locator(`[data-key="${k}"]`);
        await key('copy-choose').waitFor();
        await pic(page, '1-off');
        await key('copy-choose').click();
        await key('copy-place-other-row').click();
        await key('copy-path').waitFor();
        await pic(page, '2-typed');
        await key('copy-place-0-row').click();
        assert.equal(await page.locator('input[name="copy-place"]:checked').count(), 1);
        await pic(page, '3-picked');
        await key('copy-turn-on').click();
        await key('copy-code-value').waitFor();
        await page.waitForTimeout(300);  // the open animation (kit/motion.css) has ended
        await pic(page, '4-code');
        await page.locator('dialog[open]').getByRole('button', {name: 'Later'}).click();
        await key('copy-unwritten').waitFor();
        await page.waitForFunction(() => !document.querySelector('dialog[open]'));
        assert.ok(!(await page.content()).includes(COPY_CODE), 'the code left the page with its window');
        await pic(page, '5-first-copy');
        assert.deepEqual(errors, []);
        await context.close();
      }
      for (const [name, copy] of [['6-on', COPY], ['7-problem', {...COPY, shown: 'problem', problem, place: 'Disk “Backup”', last_ok: '2026-11-07T08:12:00Z'}]]) {
        const {context, page, errors} = await open(browser, width, {copy});
        await page.locator('[data-key="copy-last"]').filter({hasText: '1,284 files · 312 MB'}).waitFor();
        await pic(page, name);
        assert.deepEqual(errors, []);
        await context.close();
      }
    }));
  } finally { await browser.close(); }
});

async function shot(page, locator, name) {
  await locator.scrollIntoViewIfNeeded();
  await locator.screenshot({path: path.join(OUT, name + '.png')});
}
