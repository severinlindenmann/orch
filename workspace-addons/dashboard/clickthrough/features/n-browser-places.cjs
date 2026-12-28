// Where the helper's browser shows (ORCH-1494): with the browser add-on on, the Browser page (its tab) lists every
// helper's browser. A click-through cannot start a real browser, so a browser that ended a minute ago stands in (its
// state file, as the broker leaves it): the Browser page lists it under "Ended today" as a link, its ticket shows one
// quiet "ended" line and no picture, and the ticket's live view (#ticket/<id>?browser=open) says no browser is open,
// with Hide taking it away again. With nothing at all the Browser page shows its one empty state. The live pictures
// and the preview's live state are proven in the add-on's tests (test_live_view.py) and tests/browse_places.test.js.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Browser page: ended today as a link, the quiet line on the ticket, the live view opens and hides, Locked mode on and off',
  covers: ['page:ticket'],
  async run({ page, open, reload, must, text, orch, workspace, addonOn, addonOff, until, shot }) {
    await open('#home');
    await addonOn('browse');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'browser'), 'the Browser tab');
    await open('#addon/browse');
    // Locked mode (ORCH-4538): on Linux and macOS a workspace has the shared browser, where every site opens; one switch gives each
    // ticket a browser that only reads the listed sites. Anywhere else the list always counts and there is no switch.
    await page.locator('[data-key="browse-sites-draft"]').waitFor({ timeout: 30000 });
    const lock = page.getByRole('switch', { name: 'Locked mode' });
    const locked = async on => {
      await page.waitForFunction(v => document.querySelector('[data-key="browse-lock-switch"]')?.getAttribute('aria-checked') === v, String(on), { timeout: 60000 });
      must(JSON.parse(orch('browse', 'locked', '--json')).locked === on, 'the command does not say locked mode is ' + (on ? 'on' : 'off'));
    };
    if (process.platform !== 'win32') {
      await locked(false);
      must(!/Which sites may helpers open/.test(await text()), 'the page asks for sites although every site opens');
      if (shot) await shot('locked-off');
      await lock.click();
      await locked(true);
      await reload();
      await locked(true);
      if (shot) await shot('locked-on');
    } else must(!(await lock.count()), 'the switch shows on a computer without a shared browser');
    // no site is allowed yet: the page asks for that first, and has no quiet line (ORCH-4802)
    await page.getByText('Which sites may helpers open?').waitFor({ timeout: 30000 });
    must(!(await page.getByText('No helper is using a browser right now').count()), 'the quiet line shows with no allowed site');
    must(!(await page.getByRole('button', { name: /Open the helper’s browser/ }).count()), 'a preview shows with no browser');

    const tid = JSON.parse(orch('ticket', 'new', 'Look up the opening hours of the bakery', '--json')).id;
    const run = path.join(workspace, '.orch', 'addons', 'browse', 'run', tid);
    fs.mkdirSync(run, { recursive: true });
    fs.writeFileSync(path.join(run, 'state.json'), JSON.stringify({ state: 'ended', why: 'closed after 15 minutes without a command' }));
    await reload();
    await page.getByText(/Ended today/).waitFor({ timeout: 30000 });
    const link = page.getByRole('link', { name: 'Look up the opening hours of the bakery' });
    await link.waitFor({ timeout: 30000 }).catch(async () => { throw new Error('the ended browser is not a link on the Browser page:\n' + (await text()).slice(0, 400)); });
    must(/ended at \d\d:\d\d/.test(await text()), 'the ended line does not say when');
    await link.click();
    await page.getByText(/The helper’s browser ended at \d\d:\d\d\./).waitFor({ timeout: 30000 });
    must(!(await page.getByRole('button', { name: /Open the helper’s browser/ }).count()), 'an ended browser still shows a picture to open');

    await open('#ticket/' + tid + '?browser=open');
    await page.waitForFunction(() => ['none', 'ended'].includes(document.querySelector('.bview')?.dataset.state), null, { timeout: 30000 });
    must(!(await page.getByRole('button', { name: 'Stop browser' }).count()), 'Stop shows with no browser open');
    await page.getByRole('button', { name: 'Hide' }).click();
    await page.waitForFunction(() => !document.querySelector('.bview') && !location.hash.includes('browser=open'), null, { timeout: 10000 });
    await reload();
    must(!(await page.locator('.bview').count()), 'the live view came back after Hide and a reload');
    fs.rmSync(path.join(run, 'state.json'));
    if (process.platform !== 'win32') {
      await open('#addon/browse');
      await lock.click();
      await locked(false);
    }
    await addonOff('browse');
  },
};
