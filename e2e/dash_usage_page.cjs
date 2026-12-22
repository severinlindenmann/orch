// USG-1 browser half: changes every rule on the dashboard's Usage page once, like a person (ORCH-893), with one
// Save for all of them (ORCH-83, owner picked draft C).
// Not a node --test file: it needs the real services its scenario starts. Run it as `e2e/run.sh USG-1` (scenarios_usage.py).
// usage: PW_DIR=<node_modules holding playwright> node dash_usage_page.cjs <dashboard url> <sign-in link> page|home [shots dir]
//   page: Change rules, a refused limit (shown before Save), a limit, order, off, an end date and back, a credit's end
//         date, a ready-made spread, one Save; then Switch by itself (its own click)
//   home: the Usage warning row on Home and its Got it
// Prints one JSON line with what it saw; exits 1 on a failed step (the message says which).
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');  // waits out the sign-in page's reload (ORCH-4056)
const [base, launch, part, shots] = process.argv.slice(2);
const T = 30000;

async function until(what, fn, ms = T) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await fn().catch(() => false)) return; await new Promise(r => setTimeout(r, 300)); }
  throw new Error('timed out: ' + what);
}
function check(cond, msg) { if (!cond) throw new Error(msg); }

(async () => {
  const out = { errors: [], steps: [], noOverflow: true, refused: '' };
  const b = await headless.launch(chromium);
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  p.on('pageerror', e => out.errors.push(e.message));
  const step = s => out.steps.push(s);
  const shot = async name => { if (shots) await p.screenshot({ path: `${shots}/usage-${name}.png`, fullPage: true }); };
  // the dashboard and every frame in it (Usage is its own frame): nothing wider than its own window
  const wide = async () => {
    for (const fr of p.frames()) {
      const ok = await fr.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1).catch(() => true);
      if (!ok) return false;
    }
    return true;
  };
  try {
    await signIn(p, launch);  // sign in the way a person does; without it every click is refused (watch-only)

    if (part === 'home') {
      await p.goto(base + '/#home');
      // Home shows the row's text (the title 'Usage: every account is at or near its limit' stays in orch needs).
      // An add-on's rows change no file the dashboard watches, so its copy of the state takes them in at the next
      // safety rebuild, up to 2 minutes later (state_cache SAFETY_AGE, ORCH-522): look again until then (ORCH-1611)
      const row = p.getByText(/To go on sooner, .* in Usage/).first();  // ORCH-4918: its last sentence, whatever state it is in
      await until('the Usage warning on Home', async () => {
        if (await row.isVisible()) return true;
        await p.reload(); await p.waitForTimeout(3000);
        return row.isVisible();
      }, 150000);
      await shot('home-warning');
      await p.getByRole('button', { name: 'Got it' }).first().click();
      await until('warning gone from Home', async () => !(await row.isVisible()));
      step('Home warning, Got it');
    } else {
      await p.goto(base + '/#addon/usage');
      // the page is the Usage add-on's own frame
      await until('usage frame', async () => !!p.frames().find(f => /\/addon\/usage\//.test(f.url())));
      const f = p.frames().find(fr => /\/addon\/usage\//.test(fr.url()));
      // ORCH-83: Change rules turns the page into one form; every change waits for the one Save
      const edit = f.locator('#edit');
      await until('Change rules ready', async () => await edit.isVisible() && await edit.isEnabled());
      await edit.click();
      await f.locator("[aria-label='Use backup earlier']").waitFor({ timeout: T });
      const barText = async () => (await f.locator('[data-save-bar]').innerText()).replace(/\s+/g, ' ');

      // a limit: 150 % is refused in plain words before Save (the what-if line), 85 % is kept
      const lim = f.locator("[aria-label='Limit for maria, per 5 hours']");
      await lim.fill('150');
      const tryLine = f.locator('[data-whatif]');
      await until('the refusal before Save', async () => /at most 100%/.test(await tryLine.innerText()));
      out.refused = await tryLine.innerText();
      await lim.fill('85');
      step('limit refused before Save, then 85');

      // order and off: nothing moves until Save
      await f.locator("[aria-label='Use backup earlier']").click();
      await f.locator("[aria-label='Use OpenAI credit']").uncheck();
      step('order, off (not saved yet)');

      // an end date for maria (the 28th of next month), then back to No end: it leaves the list again
      const pickEnd = async who => {
        await f.locator(`[aria-label='End for ${who}']`).selectOption('pick');
        const dlg = f.locator('dialog[open]:not(.ui-closing)');  // the last calendar may still be closing
        await dlg.waitFor({ timeout: T });
        await dlg.getByRole('button', { name: 'Next month' }).click();
        await dlg.locator('button[aria-label^="28 "]').first().click();
        await until(`${who} ends in the list`, async () => (await barText()).includes(`${who} ends `));
      };
      await pickEnd('maria');
      await shot('end-date-picked');
      await f.locator("[aria-label='End for maria']").selectOption('');
      await until('maria end gone from the list', async () => !(await barText()).includes('maria ends '));
      step('end date set and back, not saved');
      // a credit ends itself: its end is saved with the rest
      await pickEnd('OpenAI credit');
      step('credit end date');

      // a ready-made spread
      await f.getByRole('button', { name: /Even spread/ }).first().click();
      await until('spread in the list', async () => (await barText()).includes('How work is spread: Even spread'));
      step('Even spread (not saved yet)');
      const words = await barText();
      for (const w of ['maria 5-hour limit 90% → 85%', 'backup moves to second', 'OpenAI credit turned off', 'OpenAI credit ends ']) {
        check(words.includes(w), `the Save bar does not list '${w}': ${words}`);
      }
      out.bar = words;
      await shot('pending');

      // one Save for all of them
      await f.locator('[data-f=bar-save]').click();
      await until('Change rules closed after Save', async () => await edit.isVisible(), 60000);
      check(await f.locator('[data-save-bar]').isHidden(), 'the Save bar stayed after Save');
      const subs = await f.locator('section[aria-label=Subscriptions] .usage-tile strong').allInnerTexts();
      check(subs.indexOf('backup') === 1, 'backup is not second after Save: ' + subs.join(', '));
      step('Save');

      // Switch by itself stays its own click
      const sw = f.locator('#auto');
      check(!(await sw.isChecked()), 'Switch by itself was on before the click');
      await sw.click();
      await until('switch on', () => sw.isChecked());
      step('Switch by itself on');

      out.noOverflow = await wide();
      await shot('1440');
      // the UX checklist widths (R7.6): 1280, 1920 and 390, each without sideways scroll
      for (const [w, hh] of [[1280, 800], [1920, 1080], [390, 844]]) {
        await p.setViewportSize({ width: w, height: hh }); await p.waitForTimeout(600);
        out.noOverflow = out.noOverflow && await wide();
        await shot(String(w));
      }
    }
  } catch (err) {
    await shot('failed').catch(() => {});
    console.error(err.stack || String(err)); console.error('steps done: ' + out.steps.join(', '));
    await b.close(); process.exit(1);
  }
  await b.close();
  console.log(JSON.stringify(out));
})();
