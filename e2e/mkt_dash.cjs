// ORCH-4319 browser half of A-MKT2 (the Marketplace, draft B of ORCH-3575): Settings > Add-ons like a person.
// usage: PW_DIR=<node_modules dir> node mkt_dash.cjs dash <dashboard url> <sign-in link> <shots dir> <plan json>
//        PW_DIR=<node_modules dir> node mkt_dash.cjs text <shots dir> <name> <text file>
// dash: the plan is [{name, label, tier}] in order. For each: Add on its row (the window asks about this one add-on:
// Turn on <name>; a built-in one that is here but off: its switch), its switch is on, its page opens (#addon/<name>,
// when it has one), then it goes again: Remove (From orch) or its switch off (Built in: no Remove). Pictures of the list
// and of each step at 1280 and 390. Prints one JSON line.
// text: a CLI transcript drawn as a page, pictures at 1280 and 390 (the CLI half of the journeys).
const path = require('path');
const fs = require('fs');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs');  // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');
const { addReport } = require('./add_report.cjs');
const WAIT = 60000, RUN = 420000;  // an add is one install and one restart of orch: minutes on a busy computer
const SIZES = [[1280, 800], [390, 844]];

async function shoot(page, dir, name, full = false) {
  if (!dir) return;
  const was = page.viewportSize();
  for (const [w, h] of SIZES) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(dir, `${name}-${w}.png`), fullPage: full });
  }
  await page.setViewportSize(was);
}

async function text(dir, name, file) {
  const b = await headless.launch(chromium);
  const page = await (await b.newContext()).newPage();
  const esc = s => s.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  const body = esc(fs.readFileSync(file, 'utf8'));
  await page.setContent(`<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width"><style>body{margin:0;background:#0f1115;color:#e6e8eb;font:13px/1.45 ui-monospace,Menlo,monospace}pre{margin:0;padding:16px;white-space:pre-wrap;overflow-wrap:anywhere}</style></head><body><pre>${body}</pre></body></html>`);
  await shoot(page, dir, name, true);
  await b.close();
  console.log(JSON.stringify({ ok: true }));
}

async function dash(base, launch, dir, plan) {
  const out = { rows: {}, repeats: [], steps: [], errors: [] };
  const b = await headless.launch(chromium);
  const page = await (await b.newContext()).newPage();
  await page.setViewportSize({ width: 1280, height: 800 });
  page.on('pageerror', e => out.errors.push(e.message));
  let loads = 0;  // full page loads: a reload closes the add window
  page.on('load', () => loads++);
  const key = k => page.locator(`[data-key="${k}"]`);
  await signIn(page, launch, WAIT);
  // back to Settings > Add-ons: an add-on page (a frame of its own server) can keep the old page's load open, so
  // wait for the address only, then for the list; once more with a fresh load when orch was just restarting
  const home = async () => {
    for (let i = 0; ; i++) {
      try {
        await page.goto(base + '/#settings', { waitUntil: 'commit', timeout: WAIT });
        await key('settings-home').waitFor({ timeout: WAIT });
        return;
      } catch (e) {
        if (i >= 1) throw e;
        await page.goto('about:blank');
      }
    }
  };
  // a row stays open while the page lives: open it only when it is closed
  const openRow = async name => {
    const b = key('settings-row-open-' + name);
    if ((await b.getAttribute('aria-expanded')) !== 'true') await b.click();
    await key('settings-why-' + name).waitFor({ timeout: WAIT });
  };
  await home();
  // the Marketplace: every add-on of the plan has a row under the heading that says where it comes from, and the row
  // does not say it again (ORCH-4802)
  for (const a of plan) {
    const group = page.locator('[data-tier-group]').filter({ has: key('settings-row-' + a.name) });
    out.rows[a.name] = await group.locator('.mkt-group-h h3').textContent({ timeout: WAIT }).catch(() => null);
    if (await key('settings-src-' + a.name).count()) out.repeats.push(a.name);
  }
  await shoot(page, dir, 'list', true);
  await key('settings-filter-none').click();
  await shoot(page, dir, 'list-not-added');
  await key('settings-filter-all').click();
  for (const a of plan) {
    const step = { name: a.name, added: false, on: false, page: null, gone: false };
    out.steps.push(step);
    await home();
    // a built-in one that an earlier run left here (off, it cannot be removed) has its switch instead of Add
    const add = key('settings-add-' + a.name), off = key('settings-switch-' + a.name);
    await add.or(off).first().waitFor({ timeout: WAIT });
    if (a.tier === 'built-in' && await off.count()) {
      await off.click();
      await page.locator('dialog[open]').getByRole('button', { name: 'Turn on', exact: true }).click();
      for (const end = Date.now() + RUN; (await off.getAttribute('aria-checked').catch(() => '')) !== 'true' && Date.now() < end;) await page.waitForTimeout(1000);
    } else {
      const before = loads;
      await add.click();
      const dlg = page.locator('dialog[open]');
      // the window asks about this one add-on; its button names it like the heading, "Turn on Browser?" (ORCH-6599)
      const asks = (await dlg.locator('h2', { hasText: /^Turn on .+\?$/ }).innerText({ timeout: WAIT })).trim();
      await dlg.getByRole('button', { name: asks.slice(0, -1), exact: true }).click();
      await dlg.locator('h2', { hasText: /add-ons? (is|are) on/ }).waitFor({ timeout: RUN })
        .catch(async () => {
          // the window can be gone (the page loaded again, ORCH-6457): addReport waits for no element
          const r = await addReport(page, a.name, loads - before);
          await shoot(page, dir, `${a.name}-add-failed`).catch(() => {});
          console.error(r.full + (out.errors.length ? `\npage errors: ${out.errors.join(' | ').slice(0, 400)}` : ''));
          throw Object.assign(new Error(r.line), { addFailed: true });
        });
      await dlg.getByRole('button', { name: 'Close' }).click();
    }
    step.added = true;
    await home();
    const sw = key('settings-switch-' + a.name);
    await sw.waitFor({ timeout: WAIT });
    for (const end = Date.now() + WAIT; (await sw.getAttribute('aria-checked')) !== 'true' && Date.now() < end;) await page.waitForTimeout(500);
    step.on = (await sw.getAttribute('aria-checked')) === 'true';
    await openRow(a.name);
    await key('settings-row-' + a.name).scrollIntoViewIfNeeded();
    await shoot(page, dir, `${a.name}-added`);
    // it works after the add: its page opens in the dashboard (add-ons without a page have no address)
    if (a.page) {
      await page.goto(base + '/#addon/' + a.name);
      // its page has drawn: a heading or its own frame in the main area, and no Page not found
      const drawn = await page.locator('main h1, main iframe.embed').first().waitFor({ timeout: WAIT }).then(() => true, () => false);
      const notFound = await page.getByText('Page not found').count();
      step.page = notFound ? 'not found' : drawn ? 'opens' : 'blank';
      await shoot(page, dir, `${a.name}-page`);
    }
    // and it goes again: Remove for one from orch, the switch for a built-in one (no Remove)
    await home();
    await openRow(a.name);
    if (a.tier === 'built-in') {
      step.noRemove = !(await key('settings-remove-' + a.name).count());
      await key('settings-switch-' + a.name).click();
      for (const end = Date.now() + RUN; (await key('settings-switch-' + a.name).getAttribute('aria-checked').catch(() => 'true')) !== 'false' && Date.now() < end;) await page.waitForTimeout(1000);
      step.gone = (await key('settings-switch-' + a.name).getAttribute('aria-checked')) === 'false';
    } else {
      await key('settings-remove-' + a.name).click();
      await page.locator('dialog[open]').getByRole('button', { name: 'Remove', exact: true }).click();
      await home();
      for (const end = Date.now() + RUN; !(await key('settings-add-' + a.name).count()) && Date.now() < end;) { await page.waitForTimeout(2000); await home(); }
      step.gone = !!(await key('settings-add-' + a.name).count());
    }
    await key('settings-row-' + a.name).scrollIntoViewIfNeeded();
    await shoot(page, dir, `${a.name}-removed`);
  }
  await home();
  await shoot(page, dir, 'list-end', true);
  await b.close();
  console.log(JSON.stringify(out));
}

const [mode, ...rest] = process.argv.slice(2);
(mode === 'text' ? text(rest[0], rest[1], rest[2]) : dash(rest[0], rest[1], rest[2], JSON.parse(rest[3])))
  .catch(e => { console.error(e.addFailed ? 'ADD-FAILED ' + e.message : e.stack || String(e)); process.exit(1); });
