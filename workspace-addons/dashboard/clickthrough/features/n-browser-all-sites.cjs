// All sites (ORCH-6376): a switch on top of the browser's Allowed sites that only a person turns on.
// - With no site allowed the switch is there, off. The person adds a site, turns the switch on, reloads: still on, the
//   list is kept. Turned off, the list counts again.
// - A * typed into the list turns the same switch on, after a line that says what it does.
// - A helper cannot turn it on; it asks with one card (this site, or all sites), and the person's answer does it.
const fs = require('node:fs');
const path = require('node:path');

// orch as the stand-in helper
const HELPER = "import os, runpy, sys\nos.environ.update(ORCH_AGENT='standin')\n"
  + "sys.argv = ['orch', *sys.argv[1:]]\nrunpy.run_module('orch', run_name='__main__', alter_sys=True)";

module.exports = {
  name: 'Browser: All sites on and off, the list kept, by * and by a helper’s card',
  covers: ['answer', 'page:ticket'],
  async run({ page, open, reload, act, must, orch, python, workspace, addonOn, addonOff, until, seen, shot }) {
    await page.setViewportSize({ width: 1280, height: 900 });
    const by = key => page.locator(`[data-key="${key}"]`);
    const file = path.join(workspace, '.orch', 'addons', 'browse', 'sites', '_workspace.json');
    const saved = () => { try { return JSON.parse(fs.readFileSync(file, 'utf8')); } catch { return {}; } };
    const button = by('browse-all-switch');
    const shows = async on => {
      for (let i = 0; i < 60; i += 1) {
        if (await button.count() && await button.getAttribute('aria-checked') === String(on) && await button.isEnabled()) return;
        await page.waitForTimeout(250);
      }
      throw new Error(`the switch does not show ${on ? 'on' : 'off'}`);
    };
    await open('#home');
    await addonOn('browse');
    await open('#addon/browse');
    // on Linux and macOS the list only counts in locked mode (ORCH-4538): before that there is no All sites switch
    const lock = by('browse-lock-switch');
    if (process.platform !== 'win32') {
      await lock.waitFor();
      must(!(await button.count()), 'All sites shows although the shared browser opens every site anyway');
      await lock.click();
    }
    await shows(false);
    if (shot) await shot('first', by('browse-sites'));

    // one site on the list, then the switch
    await by('browse-sites-draft').fill('sbb.ch');
    await by('browse-sites-add-btn').click();
    await seen(['sbb.ch', 'Remove']);
    must(!saved().all, 'adding a site turned All sites on');
    await shows(false);
    if (shot) await shot('off', by('browse-sites'));
    await button.click();
    await shows(true);
    await reload();
    await shows(true);
    must(saved().all === true && saved().sites.length === 1, 'the switch is not saved, or the list is gone: ' + JSON.stringify(saved()));
    must((await by('browse-sites').innerText()).includes('sbb.ch'), 'the list is gone while All sites is on');
    if (shot) await shot('on', by('browse-sites'));
    must(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the page scrolls sideways');
    await button.click();
    await shows(false);
    await reload();
    await shows(false);
    must(!saved().all && saved().sites.length === 1, 'off does not bring the list back: ' + JSON.stringify(saved()));

    // * in the list is the same switch, and says so first
    await by('browse-sites-draft').fill('*, post.ch');
    await by('browse-sites-add-btn').click();
    await by('browse-check-all').waitFor();
    must(!saved().all, 'the * was saved before the person confirmed it');
    if (shot) await shot('star', by('browse-check'));
    await by('browse-check-add').click();
    await shows(true);
    must(saved().sites.length === 2, 'the site beside the * was not added: ' + JSON.stringify(saved()));
    await button.click();
    await shows(false);

    // a helper cannot do it, but it can ask
    const tid = JSON.parse(orch('ticket', 'new', 'Compare three hotels in Bern', '--json')).id;
    orch('check', 'add', tid, 'Compare the prices');
    let refused = '';
    try { orch('browse', 'sites', 'add', '--workspace', '*'); } catch (e) { refused = String(e.stdout || '') + String(e.stderr || '') + e.message; }
    must(refused && !saved().all, 'a helper turned All sites on');
    python(HELPER, 'browse', 'ask-site', 'hotel-bern.ch', 'The prices are on their own page', '--ticket', tid);
    await until(s => (s.tickets || []).find(t => t.id === tid)?.questions?.length, 'the helper’s card');
    await open('#ticket/' + tid);
    await page.getByText('Allow all sites').first().waitFor();
    if (shot) await shot('card');
    await act('answer', () => page.getByRole('button', { name: 'Allow all sites' }).first().click());
    must(!saved().all, 'the page itself turned it on: only the helper’s next browser step acts on the answer');
    try { python(HELPER, 'browse', 'look', '--ticket', tid); } catch { /* no browser is open */ }
    must(saved().all === true, 'the person’s answer did not turn All sites on: ' + JSON.stringify(saved()));
    await open('#addon/browse');
    await shows(true);
    await button.click();
    await shows(false);
    if (process.platform !== 'win32') {
      await lock.click();
      await button.waitFor({ state: 'detached' });
    }
    await addonOff('browse');
  },
};
