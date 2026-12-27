// The workspace's one browser, watch or control (ORCH-4536). On a Linux computer with Xvfb, x11vnc and a full Chromium: a
// helper has a sign-in page open in the real browser; the person sees it live in the ticket, presses Control, types the
// sign-in on the real screen while the helper's connection is gone, gives back, and the ticket says who controlled when.
// Anywhere else (a Mac keeps the browser's window and the small live view; CI's Ubuntu has no x11vnc) the ticket shows no
// such view and the server refuses one.
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');

const has = name => { try { execFileSync('which', [name], { stdio: 'ignore' }); return true; } catch { return false; } };
const PY = `import json, sys
from pathlib import Path
from orch_browse import shared
root = Path(sys.argv[2])
print(json.dumps(shared.attach(root, sys.argv[3]) if sys.argv[1] == 'attach' else shared.stop(root)))`;
const SIGN_IN = `<!doctype html><title>Sign in · Office Partners</title><body style="font:20px sans-serif;margin:80px auto;width:420px">
<h1>Sign in</h1><form method="post"><p><label>Email<br><input name="email" autofocus style="font:inherit;width:100%"></label></p>
<p><label>Password<br><input name="password" type="password" style="font:inherit;width:100%"></label></p><button style="font:inherit">Sign in</button></form>`;

module.exports = {
  name: 'Browser: watch the workspace’s browser, take control, sign in, give back',
  covers: ['page:ticket'],
  async run({ page, open, reload, must, orch, home, workspace, addonOn, addonOff, until, shot }) {
    await open('#home');
    await addonOn('browse');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'browser'), 'the Browser tab');
    const tid = JSON.parse(orch('ticket', 'new', 'Check our listing on the partner site', '--json')).id;
    orch('check', 'add', tid, 'Open the partner directory');
    const browsers = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.homedir(), '.cache', 'ms-playwright');
    const real = process.platform === 'linux' && has('Xvfb') && has('x11vnc') && fs.existsSync(browsers)
      && fs.readdirSync(browsers).some(d => /^chromium-\d+$/.test(d));
    if (!real) {
      await open('#ticket/' + tid);
      must(!(await page.locator('[data-live-screen]').count()), 'a view of the shared browser shows without one');
      await addonOff('browse');
      return;
    }
    // the browser program outlives this call, so it runs on the demo server's own Python (a `uv run` one is gone after)
    const exe = /exec "([^"]+)"/.exec(fs.readFileSync(path.join(home, 'bin', 'orch'), 'utf8'))[1];
    const shared = what => execFileSync('env', ['-i', `HOME=${home}`, `USERPROFILE=${home}`, `ORCH_HOME=${path.join(home, 'orch')}`,
      'ORCH_HOME_STRICT=1', `PATH=${process.env.PATH}`, exe, '-I', '-c', PY, what, workspace, tid], { encoding: 'utf8', timeout: 60000 });
    const cache = path.join(home, '.cache');
    fs.mkdirSync(cache, { recursive: true });
    if (!fs.existsSync(path.join(cache, 'ms-playwright'))) fs.symlinkSync(browsers, path.join(cache, 'ms-playwright'));
    const sent = [];
    const site = http.createServer((q, r) => {
      let body = '';
      q.on('data', d => { body += d; });
      q.on('end', () => {
        if (q.method === 'POST') { sent.push(Object.fromEntries(new URLSearchParams(body))); r.setHeader('Set-Cookie', 'session=anna; Path=/'); }
        r.setHeader('Content-Type', 'text/html; charset=utf-8');
        r.end(q.method === 'POST' || /session=anna/.test(q.headers.cookie || '') ? '<title>Office Partners</title><h1>Welcome back</h1>' : SIGN_IN);
      });
    });
    await new Promise(ok => site.listen(0, '127.0.0.1', ok));
    const url = `http://localhost:${site.address().port}/sign-in`, chromium = page.context().browser().browserType();
    try {
      const { endpoint } = JSON.parse(shared('attach'));
      const up = await fetch(endpoint + '/json/version');
      must(up.ok, 'the browser did not start: ' + (await up.text()));
      const helper = await chromium.connectOverCDP(endpoint);
      const tab = await helper.contexts()[0].newPage();
      await tab.goto(url);

      await open('#ticket/' + tid);
      const view = page.locator('[data-live-screen] .bview');
      const phase = (state, control) => page.waitForFunction(([s, c]) => { const v = document.querySelector('[data-live-screen] .bview'); return v && v.dataset.state === s && v.dataset.control === c; }, [state, control], { timeout: 20000 })
        .catch(async () => { throw new Error(`the view is not ${state} with ${control}: ` + (await view.innerText().catch(() => 'no view'))); });
      await phase('live', 'helper');
      await view.getByText('You are watching. Nothing you press reaches the browser.').waitFor();
      await page.waitForTimeout(1500);   // the first whole picture
      if (shot) await shot('watching');
      await view.locator('canvas').first().click();
      await page.keyboard.type('nothing');   // not into the site, and no shortcut of the page either (n: New ticket)
      must(page.url().includes('#ticket/' + tid), 'typing on the watched picture left the ticket');

      await view.getByRole('button', { name: 'Control', exact: true }).click({ timeout: 5000 });
      await phase('live', 'person');
      await page.waitForTimeout(1500);
      must(!helper.isConnected(), 'the helper is still connected while the person controls');
      if (shot) await shot('controlling');
      await page.keyboard.type('anna@example.com');
      await page.keyboard.press('Tab');
      await page.keyboard.type('Pa55-w');
      // Playwright puts an ö in without a key press; a Swiss keyboard presses one
      await page.evaluate(() => { for (const t of ['keydown', 'keyup']) document.activeElement.dispatchEvent(new KeyboardEvent(t, { key: 'ö', code: 'Semicolon', bubbles: true, cancelable: true })); });
      await page.keyboard.type('rt!');
      await page.waitForTimeout(700);
      if (shot) await shot('typed');
      await page.keyboard.press('Enter');
      for (let i = 0; i < 50 && !sent.length; i += 1) await page.waitForTimeout(100);
      must(sent.length === 1 && sent[0].email === 'anna@example.com' && sent[0].password === 'Pa55-wört!',
        'the sign-in did not arrive as typed (watching typed nothing): ' + JSON.stringify(sent.map(s => ({ email: s.email, password: (s.password || '').length }))));

      await view.getByRole('button', { name: 'Give back' }).click();
      await phase('live', 'helper');
      const again = await chromium.connectOverCDP(endpoint);
      const pages = again.contexts()[0].pages();
      must(pages.length === 1, 'the person’s page is still open for the helper');
      await pages[0].reload();
      must(await pages[0].title() === 'Office Partners', 'the helper cannot use the sign-in');
      await again.close();
      const log = () => JSON.stringify(JSON.parse(orch('ticket', 'show', tid, '--json')));
      let line = null;
      for (let i = 0; i < 40 && !line; i += 1) { line = /[^"]* controlled the browser (from \d\d:\d\d to|at) \d\d:\d\d/.exec(log()); if (!line) await page.waitForTimeout(250); }
      must(line, 'the ticket does not say who controlled the browser');
      must(!log().includes('Pa55'), 'what was typed is on the ticket');

      await view.getByRole('button', { name: 'Hide' }).click();
      await page.getByRole('button', { name: 'Watch the browser' }).click();
      await phase('live', 'helper');

      await open('#addon/browse');   // the Browser page has the same view
      await page.getByRole('heading', { name: 'The shared browser' }).waitFor();
      await phase('live', 'helper');
      await page.waitForTimeout(1500);
      if (shot) await shot('page');
    } finally {
      try { shared('stop'); } catch { /* the run was stopped: its server and Python are gone, and the first error counts */ }
      site.close();
    }
    await reload();
    await page.waitForFunction(() => !document.querySelector('[data-live-screen]'), null, { timeout: 20000 });
    await addonOff('browse');
  },
};
