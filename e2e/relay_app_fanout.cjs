// MSG-I / MSG-J browser half (ORCH-2835, message-standard.md §12): the relay browser app /app like a person uses it.
// usage: PW_DIR=<node_modules holding playwright> node relay_app_fanout.cjs <mode> <invitation link> <ctl dir> <shots dir|""> ...
//   see   <ticket title> <question words> <option>   sign in, open the ticket by a click, the question card shows
//   allow <command title> <command id>               sign in, wait for ctl/click, Allow once on the command card,
//                                                    then wait for ctl/confirm and for the label without "· from the relay"
//   count <workspace id>                             sign in at phone width (the list shows), wait for ctl/look, the
//                                                    workspace's row counts 1 new; open it: the count goes (read mark)
// Prints one JSON line per step ({step, ...}); a failed step prints {fail} and exits 1.
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const [mode, link, ctl, shots, ...rest] = process.argv.slice(2);
const WIDTHS = [[1280, 800], [1920, 1080], [390, 844]];
const say = (o) => console.log(JSON.stringify(o));

async function waitFile(name, ms) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (fs.existsSync(path.join(ctl, name))) return;
    await new Promise((ok) => setTimeout(ok, 200));
  }
  throw new Error('no go for ' + name);
}

(async () => {
  const b = await headless.launch(chromium);
  const errors = [];
  let p;
  try {
    // count: phone width, so the list shows and no chat is open (an open chat is read at once)
    const view = mode === 'count' ? { width: 390, height: 844 } : { width: 1280, height: 800 };
    p = await (await b.newContext({ viewport: view })).newPage();
    p.on('pageerror', (e) => errors.push(String(e)));
    const pictures = async (name) => {
      if (!shots) return;
      for (const [w, h] of WIDTHS) {
        await p.setViewportSize({ width: w, height: h });
        await p.waitForTimeout(300);
        await p.screenshot({ path: path.join(shots, `${name}-${w}.png`), fullPage: true });
      }
      await p.setViewportSize(view);
    };
    await p.goto(link);
    await p.getByRole('button', { name: 'Sign in' }).click();
    await p.getByRole('button', { name: 'New message' }).first().waitFor({ timeout: 30000 });
    await p.locator('#b-conn[data-conn=live]').waitFor({ timeout: 30000 });
    say({ step: 'signed_in' });

    if (mode === 'see') {
      const [title, words, option] = rest;
      await waitFile('look', 180000);
      await p.getByText(title).first().click({ timeout: 30000 });
      const card = p.locator('.qcard', { hasText: words });
      await card.waitFor({ timeout: 20000 });
      await card.getByRole('button', { name: option }).waitFor();
      const item = await card.getAttribute('data-item');
      await pictures('msg-i-browser');
      say({ step: 'seen', item });
    } else if (mode === 'allow') {
      const [title, id] = rest;
      await waitFile('click', 120000);
      const card = p.locator(`.qcard[data-item="${id}"]`);
      // the card is in the conversation of the workspace it is for (no ticket yet): open it if it is not shown
      for (let i = 0; i < 30 && !(await card.count()); i++) {
        const row = p.locator('.b-row', { hasText: title });
        if (await row.count()) await row.first().click();
        else await p.locator('.b-row', { hasText: 'New message' }).first().click().catch(() => {});
        await p.waitForTimeout(1000);
      }
      await card.getByRole('button', { name: 'Allow once' }).click({ timeout: 20000 });
      await card.locator('[data-settled=allowed]').waitFor({ timeout: 20000 });
      say({ step: 'clicked', label: (await card.locator('[data-settled]').innerText()).trim() });
      await pictures('msg-j-browser-relay');
      await waitFile('confirm', 180000);
      const settled = card.locator('[data-settled]');
      let label = '';
      for (let i = 0; i < 90; i++) {
        label = (await settled.innerText().catch(() => '')).trim();
        if (label && !label.includes('from the relay')) break;
        await p.waitForTimeout(1000);
      }
      await pictures('msg-j-browser-owner');
      say({ step: 'confirmed', label });
    } else if (mode === 'count') {
      const [ws] = rest;
      await waitFile('look', 180000);
      const row = p.locator(`.b-row[data-open="${ws}"]`);
      const count = row.locator('.count');
      await count.waitFor({ timeout: 30000 });
      say({ step: 'counted', n: (await count.innerText()).trim(), label: await count.getAttribute('aria-label') });
      if (shots) await p.screenshot({ path: path.join(shots, 'msg-o-browser-new.png'), fullPage: true });
      await row.click();
      // the open chat is read: the app sends its read mark and the count goes once the relay took it
      await p.waitForFunction((id) => !document.querySelector(`.b-row[data-open="${id}"] .count`), ws, { timeout: 30000 });
      if (shots) await p.screenshot({ path: path.join(shots, 'msg-o-browser-read.png'), fullPage: true });
      say({ step: 'read' });
    } else {
      throw new Error('unknown mode ' + mode);
    }
    const real = errors.filter((e) => !/Failed to load resource/.test(e));
    if (real.length) throw new Error('script errors: ' + real.join(' | '));
    say({ step: 'done' });
    await b.close();
  } catch (e) {
    if (p && shots) await p.screenshot({ path: path.join(shots, `fail-${mode}.png`) }).catch(() => {});
    say({ fail: String(e && e.message || e).slice(0, 600) });
    await b.close().catch(() => {});
    process.exit(1);
  }
})();
