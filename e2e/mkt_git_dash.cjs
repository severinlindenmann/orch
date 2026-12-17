// ORCH-4320 browser half of B-MKT2 (an add-on from a git link, draft B of ORCH-3575): Settings > Add-ons like a person.
// usage: PW_DIR=<node_modules dir> node mkt_git_dash.cjs add|update <dashboard url> <sign-in link> <shots dir> <plan json>
//        PW_DIR=<node_modules dir> node mkt_git_dash.cjs text <shots dir> <name> <text file>
// add:    Get more > Add from a link; a link that leads nowhere says so plainly; the plan's link > Read it > the card
//         (not checked by orch, what it adds, what it may touch) > Add; the row says where it comes from.
// places: Home shows the add-on's card (its blocks, its name); its menu hides it and Show brings it back; the ticket
//         (kind other) shows the add-on's panel. Pictures at 1280, 1920 and 390.
// update: the row > Look for an update > the update card marks the new permission > Update > Go back > Remove.
// Pictures of each step at 1280 and 390. Prints one JSON line.
const path = require('path');
const fs = require('fs');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs');  // the keychain options (ORCH-615)
const { signIn } = require('./signin.cjs');
const WAIT = 60000, RUN = Number(process.env.MKT_RUN || 300000);  // a fetch and a new Python environment: seconds, minutes on a busy computer
const SIZES = [[1280, 800], [390, 844]];

// the screen a person sees (a full page shot moves the sticky bars), with `at` (a locator) scrolled to the top
async function shoot(page, dir, name, at = null, full = false) {
  const was = page.viewportSize();
  for (const [w, h] of SIZES) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(300);
    if (at) await at.first().evaluate(el => el.scrollIntoView({ block: 'start' }));
    await page.waitForTimeout(150);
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
  await shoot(page, dir, name, null, true);
  await b.close();
  console.log(JSON.stringify({ ok: true }));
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

// the row of the add-on, opened (a row stays open while the page lives: open it only when it is closed)
async function row(page, key, name) {
  const head = key('settings-row-open-' + name);
  await head.waitFor({ timeout: WAIT });
  if ((await head.getAttribute('aria-expanded')) !== 'true') await head.click();
  await key('settings-row-body-' + name).or(page.locator('#settings-row-body-' + name)).first().waitFor({ timeout: WAIT });
}

async function add(base, launch, dir, plan) {
  const out = { errors: [] };
  const { b, page, errors, key } = await open(base, launch);
  await key('link-open').evaluate(el => el.scrollIntoView({block: 'center'}));
  await key('link-open').click();
  await key('link-input').waitFor({ timeout: WAIT });
  await shoot(page, dir, 'b1-get-more', key('settings-get-more'));
  await key('link-input').fill(plan.bad);
  await key('link-read').click();
  await key('link-error').waitFor({ timeout: RUN });
  out.badSays = (await key('link-error').innerText()).trim();
  await shoot(page, dir, 'b2-link-leads-nowhere', key('settings-get-more'));
  await key('link-input').fill(plan.link);
  await key('link-read').click();
  await key('link-card-printer').waitFor({ timeout: RUN });
  out.card = (await key('link-card-printer').innerText()).trim();
  await key('link-card-printer').evaluate(el => el.scrollIntoView({block: 'center'}));
  await shoot(page, dir, 'b3-card', key('settings-get-more'));
  await key('link-add').click();
  await key('settings-row-printer').waitFor({ timeout: RUN });
  out.added = true;
  await row(page, key, 'printer');
  out.row = (await key('settings-src-printer').innerText()).trim();
  await key('settings-row-printer').evaluate(el => el.scrollIntoView({block: 'center'}));
  await shoot(page, dir, 'b4-added-row', key('settings-row-printer'));
  out.errors = errors;
  await b.close();
  console.log(JSON.stringify(out));
}

// ORCH-4320 second part: the new places, [[home_card]] on Home and [[ticket_panel]] on the ticket page
async function places(base, launch, dir, plan) {
  const out = { errors: [] };
  const { b, page, errors, key } = await open(base, launch);
  const wide = async (name, at) => {  // the three widths of the UX checklist
    for (const [w, h] of [[1280, 800], [1920, 1080], [390, 844]]) {
      await page.setViewportSize({ width: w, height: h });
      await page.waitForTimeout(300);
      await at.first().evaluate(el => el.scrollIntoView({ block: 'start' }));
      await page.waitForTimeout(150);
      await page.screenshot({ path: path.join(dir, `${name}-${w}.png`) });
    }
    await page.setViewportSize({ width: 1280, height: 800 });
  };
  await page.goto(base + '/#home', { waitUntil: 'commit', timeout: WAIT });
  const card = page.locator('[data-addon-card="printer#0"]');
  await card.waitFor({ timeout: WAIT });
  await page.waitForFunction(() => { const c = document.querySelector('[data-addon-card="printer#0"]'); return c && !c.querySelector('[data-key$="-loading"]'); }, null, { timeout: WAIT });
  const said = await card.innerText();
  out.card = /Printer/.test(said) && /Printers ready/.test(said) && !/could not|did not answer|expected form/i.test(said);
  await wide('b9-home-card', card);
  await key('home-addon-printer-0-menu').locator('summary').click();
  await key('home-addon-printer-0-hide').click();
  await card.waitFor({ state: 'detached', timeout: WAIT });
  await key('home-addon-hidden').waitFor({ timeout: WAIT });
  out.hidden = /1 add-on card is hidden/.test(await key('home-addon-hidden').innerText());
  await shoot(page, dir, 'b10-home-card-hidden', key('home-addon-hidden'));
  await key('home-addon-show').click();
  await card.waitFor({ timeout: WAIT });
  out.shownAgain = true;
  await page.goto(base + '/#ticket/' + plan.ticket, { waitUntil: 'commit', timeout: WAIT });
  const panel = page.locator('[data-addon-panel="printer#0"]');
  await panel.waitFor({ timeout: WAIT });
  await page.waitForFunction(() => { const c = document.querySelector('[data-addon-panel="printer#0"]'); return c && !c.querySelector('[data-key$="-loading"]'); }, null, { timeout: WAIT });
  out.panel = /Printing/.test(await panel.innerText()) && /Printers/.test(await panel.innerText());
  await wide('b11-ticket-panel', panel);
  out.errors = errors;
  await b.close();
  console.log(JSON.stringify(out));
}

async function update(base, launch, dir) {
  const out = { errors: [] };
  const { b, page, errors, key } = await open(base, launch);
  await row(page, key, 'printer');
  await key('link-look-printer').click();
  try {
    await key('link-update-printer').waitFor({ timeout: RUN });
  } catch (e) {
    await shoot(page, dir, 'fail-look');
    throw new Error('no update card; the page says: ' + (await page.locator('body').innerText()).slice(-800).replace(/\s+/g, ' '));
  }
  out.newMarked = (await key('link-new-network').count()) > 0 && /printer\.local/.test(await key('link-update-printer').innerText());
  await key('settings-row-printer').evaluate(el => el.scrollIntoView({block: 'center'}));
  await shoot(page, dir, 'b5-update-card', key('settings-row-printer'));
  await key('link-update-go-printer').click();
  try {
    await key('link-update-printer').waitFor({ state: 'detached', timeout: RUN });
  } catch (e) {
    await shoot(page, dir, 'fail-update');
    throw new Error('the update did not finish; the page says: ' + (await page.locator('[role=status],[role=alert],.toast').allInnerTexts()).join(' | ').slice(0, 800));
  }
  await key('link-back-printer').waitFor({ timeout: RUN });
  out.updated = /0\.2\.0/.test(await key('settings-row-body-printer').or(page.locator('#settings-row-body-printer')).first().innerText());
  await shoot(page, dir, 'b6-updated', key('settings-row-printer'));
  await key('link-back-printer').click();
  await page.waitForFunction(() => /0\.1\.0/.test(document.querySelector('#settings-row-body-printer')?.innerText || ''), null, { timeout: RUN });
  out.wentBack = true;
  await shoot(page, dir, 'b7-went-back', key('settings-row-printer'));
  await key('settings-remove-printer').click();
  const yes = page.getByRole('button', { name: 'Remove', exact: true });
  await yes.last().click();
  await key('settings-row-printer').waitFor({ state: 'detached', timeout: RUN });
  out.removed = true;
  await shoot(page, dir, 'b8-removed');
  out.errors = errors;
  await b.close();
  console.log(JSON.stringify(out));
}

(async () => {
  const [mode, ...a] = process.argv.slice(2);
  if (mode === 'text') return text(...a);
  const [base, launch, dir, plan] = a;
  if (mode === 'add') return add(base, launch, dir, JSON.parse(plan));
  if (mode === 'update') return update(base, launch, dir);
  if (mode === 'places') return places(base, launch, dir, JSON.parse(plan));
  throw new Error('mode is add, places, update or text');
})().catch(e => { console.error(e && e.stack || e); process.exit(1); });
