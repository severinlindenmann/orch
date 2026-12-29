// ORCH-4911 (owner picked A on 22 Dec): with one account per helper the Usage page names the way and the account the
// next helper starts on, marks this computer's login, warns about no full account while another one takes the work,
// and has no Switch by itself. Set back to switching, the page has its switch and "in use" again. The account switcher
// is a stand-in (made-up accounts, no login); the Usage add-on is off again at the end.
// SHOTS=<folder> also writes the pictures at 1280, 1920, 390 and 320, and of every account full.
const fs = require('node:fs');
const path = require('node:path');

const soon = h => new Date(Date.now() + h * 3600e3).toISOString();
const acct = (n, org, active, five, week) => ({
  number: n, email: `acct${n}@example.test`, organizationName: org, organizationUuid: `0000000${n}-0000-0000-0000-000000000000`,
  isOrganization: true, active, usageStatus: 'ok', threshold: 99.9,
  usage: { fiveHour: { pct: five, resetsAt: soon(2.08) }, sevenDay: { pct: week, resetsAt: soon(24 * n + 3), willLastToReset: true } },
  usageFetchedAt: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
});

module.exports = {
  name: 'Usage: one account per helper names the way and where the next helper starts',
  covers: ['addon.start', 'addon.act'],
  async run({ page, act, open, reload, must, home, orchAsPerson, addonOn, addonOff, slowOk }) {
    const stub = path.join(home, 'bin', 'cswap');
    const answer = path.join(home, 'switcher.json');
    const say = accounts => fs.writeFileSync(answer, JSON.stringify({ schemaVersion: 1, activeAccountNumber: 1, accounts }));
    // Usage puts the account that loses more at its weekly reset first by itself (evenpace.py), a moment after it
    // starts: HARBOR loses more per hour than LAKESIDE, so it is the next one before and after that look
    say([acct(1, 'NORTHWIND', true, 100, 44), acct(2, 'HARBOR', false, 42, 61), acct(3, 'LAKESIDE', false, 5, 75)]);
    // it can run one helper alone (`run --help` names the two options), and refuses to switch
    fs.writeFileSync(stub, `#!/bin/sh\n[ "$1 $2" = "list --json" ] && exec cat '${answer}'\n[ "$1 $2" = "run --help" ] && echo '--share-history --require-session' && exit 0\nexit 3\n`);
    fs.chmodSync(stub, 0o755);
    const frame = page.frameLocator('iframe.embed');
    const line = frame.locator('[data-status-line]');
    // the page server keeps its numbers for 20 s: ask for a fresh look, as a click on the page does
    const look = () => frame.locator('html').evaluate(async el => { await (await fetch(el.dataset.prefix + '/api/page?fresh=1')).text(); });
    const shot = async name => {
      if (!process.env.SHOTS) return;
      const was = page.viewportSize();
      for (const [width, height] of [[1280, 800], [1920, 1080], [390, 844], [320, 700]]) {
        await page.setViewportSize({ width, height });
        await page.waitForTimeout(500);
        await page.screenshot({ path: path.join(process.env.SHOTS, `${name}-${width}.png`) });
      }
      await page.setViewportSize(was);
    };
    try {
      await addonOn('usage');
      slowOk(/\/addon\/usage\//);
      orchAsPerson('usage', 'list', '--json');
      orchAsPerson('usage', 'switching', 'on');
      orchAsPerson('usage', 'route', 'start');

      await open('#addon/usage');
      const start = page.getByRole('button', { name: 'Start Usage' });
      await start.or(page.locator('iframe.embed')).first().waitFor({ timeout: 30000 });
      if (await start.isVisible()) await start.click();
      await line.waitFor({ timeout: 30000 });
      must(/^One account per helper · the next helper starts on HARBOR · 39% left this week$/.test((await line.innerText()).trim()), 'the top line does not say the way and the next account: ' + await line.innerText());
      const card = name => frame.locator('article', { has: page.locator(`strong:text-is("${name}")`) });
      must(/Next helper starts here/.test(await card('HARBOR').innerText()), 'HARBOR is not marked as the next one');
      must(/This computer’s login · full until/.test(await card('NORTHWIND').innerText()), 'the full login account is not marked');
      const all = await frame.locator('#content').innerText();
      must(!/in use/i.test(all) && !/Fix:|wait until it resets|near its limit/.test(all), 'a warning or "in use" is shown while HARBOR takes the work');
      must(!(await frame.locator('#auto-row').isVisible()), 'Switch by itself is shown, though it does nothing here');
      must((await frame.locator('#owner-tag').innerText()) === 'One account per helper', 'the way has no name where the switch was');
      await shot('usage-per-helper');

      // every account full: the one box says so and when work goes on (ORCH-4912), no second line above it
      say([acct(1, 'NORTHWIND', true, 100, 44), acct(2, 'HARBOR', false, 100, 61), acct(3, 'LAKESIDE', false, 100, 75)]);
      await look();
      await reload();
      const box = frame.locator('[data-box="all-full"]');
      await box.waitFor({ timeout: 30000 });
      must(/full until/.test(await box.innerText()), 'the box does not say when there is room again: ' + await box.innerText());
      must((await frame.locator('[data-box], [data-status-line]').count()) === 1, 'more than one box above the accounts');
      await shot('usage-per-helper-full');

      // set back to switching: the account in use and the switch are there again
      say([acct(1, 'NORTHWIND', true, 30, 44), acct(2, 'HARBOR', false, 42, 61), acct(3, 'LAKESIDE', false, 5, 75)]);
      // ORCH-5019: the page's own choice, clicked like a person
      await act('addon.act', () => frame.getByRole('button', { name: 'Switch the login' }).click());
      await look();
      await reload();
      await line.getByText('in use').waitFor({ timeout: 30000 });
      must(await frame.locator('#auto-row').isVisible(), 'Switch by itself did not come back');
    } finally {
      await addonOff('usage');
      fs.rmSync(stub, { force: true });
    }
  },
};
