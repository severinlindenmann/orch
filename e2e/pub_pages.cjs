// P10 browser half: opens shared-link and app pages of the local publish server like a person, at 1440 and 390 wide.
// usage: PW_DIR=<node_modules folder with playwright> node pub_pages.cjs <pages.json> <shots dir or ''>
// pages.json: [{"name": "viewer", "url": "http://127.0.0.1:N/f/<id>#k=<key>", "expect": ["text", ...], "status": 404?, "card": true?}, ...]
// Prints one JSON line: [{name, width, found: [texts seen], missing: [...], hscroll, layout: [...], errors: [...]}]. Exit 1 when the
// browser itself could not start; the checks are the Python half's.
const { chromium } = require(require('path').join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const fs = require('fs');
const [specFile, shots] = process.argv.slice(2);
const pages = JSON.parse(fs.readFileSync(specFile, 'utf8'));
(async () => {
  const b = await headless.launch(chromium);
  const out = [];
  for (const [w, h] of [[1440, 900], [390, 844]]) {
    const ctx = await b.newContext({ viewport: { width: w, height: h } });
    for (const pg of pages) {
      const p = await ctx.newPage();
      const errors = [];
      p.on('pageerror', e => errors.push(e.message));
      // a gone file (404) or a paused app (503) answers with that status on purpose ("status" in pages.json): only
      // there a failed load is expected; everywhere else it counts
      p.on('console', m => { if (m.type() === 'error' && !(pg.status && /Failed to load resource/.test(m.text()))) errors.push(m.text()); });
      await p.goto(pg.url, { waitUntil: 'load', timeout: 30000 }).catch(e => errors.push('goto: ' + e.message.split('\n')[0]));
      const found = [];
      for (const t of pg.expect) {
        // the file page decrypts in the browser after load: wait for the words, not for a fixed time
        if (await p.getByText(t, { exact: false }).first().waitFor({ timeout: 15000 }).then(() => true, () => false)) found.push(t);
      }
      const hscroll = await p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
      // the file page (ORCH-5076): the name never runs under the top bar's buttons, every button stays inside the window,
      // the download card's button has a normal height and a 16 px icon, and no player is left next to the card
      const layout = await p.evaluate(() => {
        const bad = [], box = s => { const e = document.querySelector(s); return e && e.getBoundingClientRect(); };
        const name = box('.pf-title h1'), acts = box('.pf-actions');
        if (name && acts && name.right > acts.left) bad.push(`the name ends at ${Math.round(name.right)}, the buttons start at ${Math.round(acts.left)}`);
        if (acts && acts.right > window.innerWidth) bad.push(`the buttons end at ${Math.round(acts.right)} of ${window.innerWidth}`);
        const big = box('.other-card .primary'), icon = box('.other-card .primary svg');
        if (big && (big.height > 48 || !icon || icon.width !== 16 || icon.height !== 16)) bad.push(`Download file is ${Math.round(big.height)} px high, its icon ${icon && Math.round(icon.width)} px`);
        if (big && document.querySelector('video,audio,#fullscreen')) bad.push('a player or its Full screen button is still there');
        return bad;
      });
      if (pg.card && !(await p.locator('.other-card').getByRole('button', { name: 'Download file' }).isVisible())) layout.push('no Download file button');
      if (shots) await p.screenshot({ path: `${shots}/p10-${pg.name}-${w}.png`, fullPage: true });
      // ORCH-4248: on a phone only the header line stays above the file; File info brings the footer and the whole name back
      const info = p.locator('#file-info');
      if (await info.count()) {
        const shown = () => Promise.all(['.pf-foot', '.pf-detail'].map(s => p.locator(s).isVisible()));
        const phone = w < 700;
        if (await info.isVisible() !== phone) layout.push(`File info is ${phone ? 'missing' : 'shown'} at ${w}`);
        if (phone) {
          if ((await shown()).some(Boolean)) layout.push('the footer or the details show before File info is pressed');
          await info.click();
          if (!(await shown()).every(Boolean)) layout.push('File info does not bring the footer and the details back');
          if (shots) await p.screenshot({ path: `${shots}/p10-${pg.name}-${w}-info.png`, fullPage: true });
        }
      } else if (await p.locator('.pf-actions').count()) layout.push('no File info button');
      out.push({ name: pg.name, width: w, found, missing: pg.expect.filter(t => !found.includes(t)), hscroll, layout, errors });
      await p.close();
    }
    await ctx.close();
  }
  await b.close();
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.message); process.exit(1); });
