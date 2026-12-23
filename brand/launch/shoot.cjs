// Used by capture.py: sign in to the demo dashboard and take the pictures of one step.
// node shoot.cjs <sign-in link> <steps as JSON> <out folder>
const { chromium } = require(process.env.PLAYWRIGHT || 'playwright');
const { launch } = require('../../e2e/headless.cjs');
const { signIn } = require('../../e2e/signin.cjs');
const [, , url, steps, out] = process.argv;

(async () => {
  const b = await launch(chromium, { headless: true });
  const page = async (desk, storageState) => (await b.newContext({
    storageState, viewport: desk ? { width: 1280, height: 800 } : { width: 390, height: 844 },
    deviceScaleFactor: desk ? 2 : 3, reducedMotion: 'reduce', colorScheme: 'dark', timezoneId: 'Europe/Zurich',
  })).newPage();
  const first = await page(true);
  await signIn(first, url);
  const state = await first.context().storageState();
  for (const s of JSON.parse(steps)) {
    const p = await page(s.desk, state);
    await p.goto(new URL(url).origin + '/#ticket/' + s.id);
    await p.waitForTimeout(2500);
    if (s.tab) await p.getByRole('tab', { name: new RegExp(s.tab) }).first().click();
    if (s.scroll) await p.getByText(s.scroll).first().evaluate(e => e.scrollIntoView({ block: 'center' }));
    if (s.click) await p.getByRole('button', { name: s.click }).first().click();
    await p.waitForTimeout(1200);
    if (!s.noshot) await p.screenshot({ path: `${out}/${s.name}.png` });
    await p.context().close();
  }
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });
