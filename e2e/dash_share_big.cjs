// P12 browser half: shares a big file from the dashboard's "Share a file" window for 30 days with a note, opens the link
// like the person who got it, and looks at Extend. Run it as `e2e/run.sh P12` (scenarios_pub.py).
// usage: PW_DIR=<node_modules holding playwright> node dash_share_big.cjs <dashboard url> <sign-in link> <file> <note> [shots dir] [most ms for the upload]
// Prints one JSON line: {link, status, note, choices, extend, errors, hscroll}; exits 1 on a failed step.
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');
const [base, launch, file, note, shots, wait] = process.argv.slice(2);
const SLOW = Number(wait || 60000); // a 450 MB file needs longer (ORCH-5204)
const SIZES = [[1280, 900], [1920, 1080], [390, 844]];

(async () => {
  const out = { errors: [], hscroll: [] };
  const b = await headless.launch(chromium);
  const p = await b.newPage({ viewport: { width: 1280, height: 900 } });
  p.on('pageerror', e => out.errors.push(e.message));
  const shot = async (page, name) => {
    for (const [width, height] of SIZES) {
      await page.setViewportSize({ width, height });
      await page.waitForTimeout(250); // the window's own opening motion
      if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)) out.hscroll.push(`${name}@${width}`);
      if (shots) await page.screenshot({ path: `${shots}/p12-${name}-${width}.png` });
    }
    await page.setViewportSize({ width: 1280, height: 900 });
  };
  const options = d => d.locator('select[aria-label="Keep it"] option').allTextContents();
  try {
    await signIn(p, launch);
    await p.goto(base + '/#addon/publish');
    const d = p.locator('dialog.share-dialog[open]').last();
    for (let i = 0; i < 4 && !(await d.count()); i++) { // a click during the list's redraw is lost (#1756)
      await p.getByRole('button', { name: 'Share a file' }).first().click({ timeout: 30000 });
      await d.waitFor({ timeout: 5000 }).catch(() => {});
    }
    await d.locator('input[type=file]').setInputFiles(file);
    out.choices = await options(d);
    await d.getByRole('button', { name: /^Keep it/ }).click();
    await d.getByRole('option', { name: 'For 30 days', exact: true }).click();
    await d.getByLabel('Note').fill(note);
    await shot(p, 'share');
    await d.getByRole('button', { name: 'Create link' }).click();
    await d.getByText(/Your link is ready/).waitFor({ timeout: SLOW });
    out.status = await d.getByText(/Your link is ready/).innerText();
    out.link = await d.getByLabel('Link', { exact: true }).inputValue();
    await shot(p, 'ready');
    await d.getByRole('button', { name: 'Close' }).last().click();

    const guest = await (await b.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
    guest.on('pageerror', e => out.errors.push('file page: ' + e.message));
    await guest.goto(out.link);
    out.note = await guest.getByText(note).first().waitFor({ timeout: SLOW }).then(() => true, () => false);
    await shot(guest, 'file-page');

    await p.getByRole('button', { name: 'More for ' + path.basename(file), exact: true }).first().click();
    await p.locator('dialog.row-menu[open]').getByRole('button', { name: 'Extend' }).click();
    const x = p.locator('dialog.share-dialog[open]').last();
    await x.getByRole('button', { name: /^Keep it/ }).waitFor({ timeout: 10000 });
    out.extend = await options(x);
    await shot(p, 'extend');
    await b.close();
    console.log(JSON.stringify(out));
  } catch (e) {
    if (shots) await p.screenshot({ path: `${shots}/p12-failed.png` }).catch(() => {});
    await b.close();
    console.error(e.message, JSON.stringify(out));
    process.exit(1);
  }
})();
