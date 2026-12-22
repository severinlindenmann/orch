// R18 browser half: the relay admin page done like a person, on the local relay's admin port.
// usage: PW_DIR=<node_modules folder with playwright> node relay_admin.cjs <admin url> <token file> <workspace A> <workspace B> <group> <shots dir or ''>
// Signs in with the token form, creates a group and puts A and B in it, allows A -> B under Who can do what and saves,
// then makes a phone code that can reach A. Every page is also opened at 390 wide (no sideways scrolling).
// Prints one JSON line with what it saw; the checks against the relay's admin API are the Python half's.
const { chromium } = require(require('path').join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const fs = require('fs');
const [admin, tokenFile, A, B, group, shots, person] = process.argv.slice(2);
const token = fs.readFileSync(tokenFile, 'utf8').trim();

(async () => {
  const b = await headless.launch(chromium);
  const out = { errors: [], narrow: {} };
  // ORCH-4159 (e2e r12 #14): reduced motion, so no shot is taken during the page's 180 ms fade (dim or blank pictures)
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  const p = await ctx.newPage();
  p.on('pageerror', e => out.errors.push(e.message));
  p.on('console', m => { if (m.type() === 'error') out.errors.push(m.text()); });
  // A page's main action: the top bar's link, or the empty state's own button while the page is empty (one filled
  // button per screen, ORCH-3776).
  const mainAction = name => p.getByRole('link', { name, exact: true }).or(p.getByRole('button', { name, exact: true })).locator('visible=true').first();
  // every running animation (a sheet sliding in, a row fading) has ended before a picture is taken
  const settled = () => p.waitForFunction(() => document.getAnimations().every(a => a.playState !== 'running'), null, { timeout: 5000 }).catch(() => {});
  const shot = async n => { if (shots) { await settled(); await p.screenshot({ path: `${shots}/r18-${n}-1440.png`, fullPage: true }); } };
  // ORCH-4159 (e2e r12 #13): the pairing QR sits inside its white box, the caption below it clear
  const qrFits = () => p.evaluate(() => {
    const box = document.querySelector('dialog.sheet .qr'), svg = box && box.querySelector('svg'), cap = box && box.parentElement.querySelector('h3');
    if (!box || !svg) return false;
    const o = box.getBoundingClientRect(), i = svg.getBoundingClientRect(), c = cap ? cap.getBoundingClientRect() : null;
    return i.width > 0 && i.left >= o.left - 0.5 && i.right <= o.right + 0.5 && i.top >= o.top - 0.5 && i.bottom <= o.bottom + 0.5 && (!c || c.top >= o.bottom - 0.5);
  });

  // sign in the way a person does: paste the admin token into the form
  await p.goto(admin + '/admin#overview');
  const field = p.locator('input[type=password]').first();
  await field.waitFor({ timeout: 15000 });
  await field.fill(token);
  await field.press('Enter');
  await p.getByRole('link', { name: 'Groups' }).first().waitFor({ timeout: 15000 });
  out.signedIn = true;

  // Groups: create one, put both workspaces in it
  await p.goto(admin + '/admin#groups');
  // (ORCH-3440 layout A: New group in the top bar opens a panel; after Create the group's own panel opens, where a
  // workspace is found by name and added with its Add button)
  await mainAction('New group').click();
  const ng = p.locator('dialog.sheet[aria-label="New group"]');
  await ng.locator('input[name=groupName]').fill(group);
  await ng.getByRole('button', { name: 'Create group' }).click();
  const gp = p.locator('dialog.sheet').filter({ has: p.getByRole('heading', { name: group, exact: true }) });
  await gp.waitFor({ timeout: 15000 });
  for (const ws of [A, B]) {
    await gp.getByRole('searchbox', { name: 'Add a workspace to this group' }).fill(ws);
    await gp.locator('.access-hit').filter({ hasText: ws }).first().getByRole('button', { name: 'Add' }).click();
    await p.getByText(`${ws} joined ${group}.`).first().waitFor({ timeout: 15000 });
  }
  await gp.getByRole('button', { name: 'Close' }).first().click();
  out.groupDone = true;
  // ORCH-4159: the Groups list counts the new members only after its refresh: shoot it once it says 2
  out.groupCount = await p.locator('tr', { hasText: group }).locator('td[data-label="Workspaces"]').filter({ hasText: /^2$/ })
    .first().waitFor({ timeout: 15000 }).then(() => 2, () => null);
  await shot('groups');

  // Who can do what: allow A -> B, save
  // (P-012: the page lists only pairs with a rule; a new pair goes through Add link, which starts empty, P-017)
  await p.goto(admin + '/admin#rules');
  // The top bar's Add link button is always there (ORCH-3779 renamed Add connection); the empty-state one shows only while no link exists,
  // and in the full run earlier scenarios have left connections on the relay (ORCH-3514)
  await mainAction('Add link').click();
  const sheet = p.locator('dialog.sheet');
  await sheet.getByLabel('From', { exact: true }).selectOption({ label: A });
  await sheet.getByLabel('To', { exact: true }).selectOption({ label: B });
  await sheet.getByRole('switch', { name: `${A} to ${B}: Send messages and files` }).check();
  await sheet.getByRole('button', { name: 'Save', exact: true }).click();
  await p.getByText('Saved').first().waitFor({ timeout: 15000 });
  // ORCH-3440: the connections list is a table, From and To in their own cells ("A" | "→ B")
  await p.getByRole('row').filter({ has: p.getByRole('cell', { name: A, exact: true }) })
    .filter({ has: p.getByRole('cell', { name: `→ ${B}`, exact: true }) }).first().waitFor({ timeout: 15000 });
  out.ruleSaved = true;
  await shot('rules');

  // Phones: a code for a person who has a right on A
  await p.goto(admin + '/admin#phones');
  // (ORCH-3440, ORCH-4140: New phone code in the top bar opens a panel. ORCH-4504: the phone belongs to a person,
  // found by name, and reaches what that person may; the Python half made the person with a right on A)
  await mainAction('New phone code').click();
  const ph = p.locator('dialog.sheet[aria-label="New phone code"]');
  await ph.getByLabel('Name', { exact: true }).fill('E2E phone');
  await ph.getByRole('searchbox', { name: 'Belongs to' }).fill(person);
  await ph.locator('.access-hit').filter({ hasText: person }).getByRole('button', { name: 'Choose' }).click();
  await ph.getByText(`It reaches the workspaces ${person} has a right on`).waitFor({ timeout: 15000 });
  await ph.getByRole('button', { name: 'Show code' }).click();
  await ph.getByText('orch://pair').first().waitFor({ timeout: 15000 });
  out.pairLink = ((await ph.innerText()).match(/orch:\/\/pair\S+/) || [''])[0];
  out.qrFits = { 1440: await qrFits() };
  await shot('phones');
  await p.setViewportSize({ width: 390, height: 844 });
  await settled();
  out.qrFits[390] = await qrFits();
  if (shots) await p.screenshot({ path: `${shots}/r18-phones-code-390.png` });

  // the same pages at phone width: no sideways scrolling
  await p.setViewportSize({ width: 390, height: 844 });
  const crumbs = { overview: 'Overview', groups: 'Groups', rules: 'Who can do what', messages: 'Messages', phones: 'Phones and browsers', problems: 'Problem reports' }; // ORCH-3779 renamed Report a problem
  for (const [r, crumb] of Object.entries(crumbs)) {
    await p.goto(admin + '/admin#' + r);
    // measure the page itself, not the one before it: its own crumb, then its own heading
    await p.waitForFunction(c => document.getElementById('crumb')?.textContent.trim() === c, crumb, { timeout: 15000 });
    await p.locator('main h1, main h2').first().waitFor({ timeout: 15000 });
    out.narrow[r] = await p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    await settled();
    if (shots) await p.screenshot({ path: `${shots}/r18-${r}-390.png`, fullPage: true });
  }
  await b.close();
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e.message); process.exit(1); });
