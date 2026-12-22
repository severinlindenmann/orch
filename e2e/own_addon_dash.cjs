// ORCH-4321 browser half of C-MKT2 (an add-on made in this workspace, the picked draft B's "Made here"): like a person.
// usage: PW_DIR=<node_modules dir> node own_addon_dash.cjs on|changed <dashboard url> <sign-in link> <shots dir> <plan json>
// on:      Settings > Add-ons says "Ink watch is ready to turn on"; Look at it opens the card (made here by whom, what
//          it adds, what it may touch); Turn on (one click); the row is on; Home shows its card (state, ink, the last
//          documents) at 1280, 1920 and 390; its page in the menu opens. Turned off, then Turn on
//          from All add-ons, from its settings page and from its page while off: each opens its card, which turns it on.
// changed: after a teammate's commit the banner says it changed; the card shows Changed, who changed it, the diff and
//          the new permission marked New; Turn on again.
// Pictures of each step at 1280 and 390. Prints one JSON line.
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs');  // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');
const WAIT = 60000;
const SIZES = [[1280, 800], [390, 844]];

async function shoot(page, dir, name, at = null, sizes = SIZES) {
  const was = page.viewportSize();
  for (const [w, h] of sizes) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(300);
    if (at) await at.first().evaluate(el => el.scrollIntoView({ block: 'start' }));
    await page.waitForTimeout(150);
    await page.screenshot({ path: path.join(dir, `${name}-${w}.png`) });
  }
  await page.setViewportSize(was);
}

async function open(base, launch) {
  const b = await headless.launch(chromium);
  const page = await (await b.newContext()).newPage();
  await page.setViewportSize({ width: 1280, height: 800 });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await signIn(page, launch, WAIT);
  await page.goto(base + '/#settings', { waitUntil: 'commit', timeout: WAIT });
  await page.locator('[data-key="settings-home"]').waitFor({ timeout: WAIT });
  return { b, page, errors, key: k => page.locator(`[data-key="${k}"]`) };
}

// the card of the open row, read (Look at it reads it from orch: wait until it shows what it adds)
async function card(page, key) {
  await key('own-banner-open-printer').click();
  await key('own-made-printer').waitFor({ timeout: WAIT });
  await page.waitForFunction(() => !/Reading it…/.test(document.querySelector('#settings-row-body-printer')?.innerText || ''), null, { timeout: WAIT });
  return (await page.locator('#settings-row-body-printer').innerText()).trim();
}

// ORCH-4743: Turn on anywhere else opens the same card in Settings, and the click there turns it on. Starts and ends on.
async function fromElsewhere(base, page, key, dir) {
  const places = [['#addons', 'addons-on-printer', 1280, 800], ['#settings/addons/printer', 'settings-switch-printer', 1920, 1080],
    ['#addon/printer', 'addon-off-on', 390, 844], ['#addons', 'addons-on-printer', 390, 844]];
  for (const [hash, button, width, height] of places) {
    await page.setViewportSize({ width, height });
    await page.goto(base + '/#settings/addons', { waitUntil: 'commit', timeout: WAIT });
    await key('settings-switch-printer').click({ timeout: WAIT });  // off first
    await key('own-open-printer').or(key('own-on-printer')).first().waitFor({ timeout: WAIT });
    await page.goto(base + '/' + hash, { waitUntil: 'commit', timeout: WAIT });
    await key(button).click({ timeout: WAIT });
    await key('own-on-printer').waitFor({ timeout: WAIT });
    await page.waitForFunction(() => document.querySelector('[data-key="own-on-printer"]')?.disabled === false, null, { timeout: WAIT });
    if (!page.url().endsWith('#settings/addons')) throw new Error('Turn on from ' + hash + ' ended on ' + page.url());
    if (await key('own-error-printer').count()) throw new Error('Turn on from ' + hash + ' shows: ' + await key('own-error-printer').innerText());
    await page.waitForTimeout(500);
    await page.screenshot({ path: path.join(dir, `c6b-from-${hash.replace(/[^a-z]+/g, '-').slice(1)}-${width}.png`) });
    const top = await key('settings-row-printer').evaluate(el => el.getBoundingClientRect().top);
    if (top < 0 || top > height / 2) throw new Error(`Turn on from ${hash} at ${width}: its card is out of view (top ${top})`);
    await key('own-on-printer').click();
    await page.waitForFunction(() => document.querySelector('[data-key="settings-switch-printer"]')?.getAttribute('aria-checked') === 'true', null, { timeout: WAIT });
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  return true;
}

async function on(base, launch, dir) {
  const out = { errors: [] };
  const { b, page, errors, key } = await open(base, launch);
  try {
    await key('own-banner-printer').waitFor({ timeout: WAIT });
  } catch (e) {
    await shoot(page, dir, 'fail-banner');
    const st = await page.evaluate(async () => { const t = document.body.innerText; const i = t.indexOf('Made here'); const j = t.indexOf('Ink'); return 'made-here@' + i + ' ink@' + j + ' tail: ' + t.slice(-600); });
    throw new Error('no ready banner; the page: ' + st.replace(/\s+/g, ' ').slice(0, 1500));
  }
  out.banner = /Ink watch is ready to turn on/.test(await key('own-banner-printer').innerText());
  await shoot(page, dir, 'c1-ready-banner', key('own-banner-printer'));
  await key('settings-tier-own').evaluate(el => el.scrollIntoView({ block: 'start' }));
  await shoot(page, dir, 'c2-made-here-row', key('settings-tier-own'));
  const text = await card(page, key);
  out.card = /Made in this workspace/.test(text) && /Helper Claude/.test(text) && /A card on Home: Ink watch/.test(text)
    && /fake-printer\/printer\.json/.test(text);
  await shoot(page, dir, 'c3-card', key('settings-row-printer'));
  await key('own-on-printer').click();
  await key('settings-switch-printer').waitFor({ timeout: WAIT });
  out.on = (await key('settings-switch-printer').getAttribute('aria-checked')) === 'true';
  await shoot(page, dir, 'c4-turned-on', key('settings-row-printer'));
  for (const b of await page.getByRole('button', { name: 'Dismiss' }).all()) await b.click().catch(() => {});  // the toast off the card
  await page.goto(base + '/#home', { waitUntil: 'commit', timeout: WAIT });
  const home = page.locator('[data-addon-card="printer#0"]');
  try {
    await home.waitFor({ timeout: WAIT });
  } catch (e) {
    await shoot(page, dir, 'fail-home');
    const t = await page.evaluate(() => [...document.querySelectorAll('[data-key^="home-addon"], [data-addon-card]')].map(x => x.getAttribute('data-key') + '|' + x.getAttribute('data-addon-card')).join(','));
    throw new Error('no Home card; found: ' + t + ' body: ' + (await page.locator('body').innerText()).replace(/\s+/g, ' ').slice(0, 900));
  }
  await page.waitForFunction(() => { const c = document.querySelector('[data-addon-card="printer#0"]'); return c && !c.querySelector('[data-key$="-loading"]'); }, null, { timeout: WAIT });
  const said = await home.innerText();
  out.home = /Ink watch/.test(said) && /Ready/.test(said) && /Cyan/.test(said) && /flyer-fr-v3\.pdf/.test(said)
    && !/could not|did not answer|expected form/i.test(said);
  await shoot(page, dir, 'c5-home-card', home, [[1280, 800], [1920, 1080], [390, 844]]);
  await page.goto(base + '/#addon/printer', { waitUntil: 'commit', timeout: WAIT });
  await page.waitForFunction(() => /Last 10 printed/.test(document.querySelector('main')?.innerText || document.body.innerText), null, { timeout: WAIT });
  out.page = /old-menu\.pdf/.test(await page.locator('body').innerText());
  await shoot(page, dir, 'c6-its-page');
  out.elsewhere = await fromElsewhere(base, page, key, dir);
  out.errors = errors;
  await b.close();
  console.log(JSON.stringify(out));
}

async function changed(base, launch, dir) {
  const out = { errors: [] };
  const { b, page, errors, key } = await open(base, launch);
  await key('own-banner-printer').waitFor({ timeout: WAIT });
  out.changed = /Ink watch changed/.test(await key('own-banner-printer').innerText());
  await shoot(page, dir, 'c7-changed-banner', key('own-banner-printer'));
  const text = await card(page, key);
  out.who = /Last changed by Ben Huber/.test(text);
  out.diff = (await key('own-diff-printer').count()) > 0 && /_blocks\(8\)/.test(await key('own-diff-printer').innerText());
  out.newMarked = (await key('link-new-network').count()) > 0;
  await shoot(page, dir, 'c8-change-card', key('settings-row-printer'));
  await key('own-on-printer').click();
  await key('settings-switch-printer').waitFor({ timeout: WAIT });
  out.onAgain = (await key('settings-switch-printer').getAttribute('aria-checked')) === 'true';
  await shoot(page, dir, 'c9-on-again', key('settings-row-printer'));
  out.errors = errors;
  await b.close();
  console.log(JSON.stringify(out));
}

(async () => {
  const [mode, base, launch, dir] = process.argv.slice(2);
  if (mode === 'on') return on(base, launch, dir);
  if (mode === 'changed') return changed(base, launch, dir);
  throw new Error('mode is on or changed');
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
