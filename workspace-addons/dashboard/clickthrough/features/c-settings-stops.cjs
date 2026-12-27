// Where a subscription stops has one word and one place (owner, ORCH-4914): Settings > Limits only links to the
// Usage page; there Change rules has one row per window and per model week, saved with the one Save, still there after a
// reload; empty is no stop, or for the 5 hours the default 90 % (ORCH-4848). The Usage page lists which account each
// helper started on today, and why (ORCH-4397). The account switcher is a stand-in (made-up accounts, no login); the
// Usage add-on is off again at the end.
// SHOTS=<folder> also writes the pictures of both pages at the run's window size.
const fs = require('node:fs');
const path = require('node:path');

const soon = h => new Date(Date.now() + h * 3600e3).toISOString();
const acct = (n, org, active, five, week, fable) => ({
  number: n, email: `acct${n}@example.test`, organizationName: org, organizationUuid: `0000000${n}-0000-0000-0000-000000000000`,
  isOrganization: true, active, usageStatus: 'ok', threshold: 99.9,
  usage: {
    fiveHour: { pct: five, resetsAt: soon(n === 1 ? 1.53 : 3.03) },
    sevenDay: { pct: week, resetsAt: soon(n === 1 ? 70 : 75), willLastToReset: true },
    scoped: [{ name: 'Fable', pct: fable, resetsAt: soon(n === 1 ? 70 : 75) }],
  },
  usageFetchedAt: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
});

module.exports = {
  name: 'Usage Change rules: stop per subscription and model, linked from Settings; started today',
  covers: ['page:settings/limits', 'addon.act'],
  async run({ page, open, reload, act, must, home, workspace, orchAsPerson, python, addonOn, addonOff, slowOk }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const stub = path.join(home, 'bin', 'cswap');
    const answer = path.join(home, 'switcher.json');
    fs.writeFileSync(answer, JSON.stringify({ schemaVersion: 1, activeAccountNumber: 2,
      accounts: [acct(1, 'NORTHWIND', false, 74, 61, 48), acct(2, 'HARBOR', true, 12, 38, 22)] }));
    fs.writeFileSync(stub, `#!/bin/sh\n[ "$1 $2" = "list --json" ] && exec cat '${answer}'\nexit 3\n`);
    fs.chmodSync(stub, 0o755);
    const own = [];  // the accounts that get stops here
    try {
      await addonOn('usage');
      slowOk(/\/addon\/usage\//);
      const list = JSON.parse(orchAsPerson('usage', 'list', '--json'));
      const id = label => list.accounts.find(a => a.label === label).id;
      const [north, harbor] = [id('NORTHWIND'), id('HARBOR')];
      own.push(north, harbor);
      orchAsPerson('usage', 'order', north, '1');
      orchAsPerson('usage', 'limit', north, '70%', '--period', '5h');
      orchAsPerson('usage', 'limit', north, '48%', '--model', 'fable');
      orchAsPerson('usage', 'limit', harbor, '90%', '--period', '5h');
      orchAsPerson('usage', 'limit', harbor, '40%', '--period', 'week');
      orchAsPerson('usage', 'limit', harbor, '50%', '--model', 'fable');
      // the helpers of today, as the before-start answers wrote them (routing.decide -> picker.routed)
      python(`import sys
from datetime import UTC, datetime
from pathlib import Path
from orch_usage import picker, store
ws = Path.cwd(); acc = {a["label"]: a for a in store.load(ws)["accounts"]}
day = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
for h, key, title, model, on, why in [
    (5, "DM1-41", "Fix login timeout", "sonnet", "NORTHWIND", "First in your order, and it had room."),
    (4, "DM1-47", "Logo variants", "fable", "HARBOR", "NORTHWIND reached its Fable stop at 48% (48% used). HARBOR is next and had room."),
    (3, "DM1-48", "Export CSV", "opus", "NORTHWIND", "First in your order, and it had room."),
    (1, "DM1-50", "Weekly report", "haiku", "HARBOR", "NORTHWIND reached its 5-hour stop at 70% (74% used). HARBOR is next and had room."),
]:
    picker.routed(ws, {"ticket": "t_" + key.lower().replace("-", ""), "key": key, "title": title}, acc[on], "helpers", model, why, day.replace(hour=max(0, day.hour - h)))
`);

      const shot = async name => {
        if (!process.env.SHOTS) return;
        const size = page.viewportSize(), box = await page.locator('iframe.embed').boundingBox();
        const h = await frame.locator('body').evaluate(b => b.scrollHeight);
        await page.setViewportSize({ width: size.width, height: Math.max(size.height, Math.ceil(box.y + h + 40)) });
        await page.waitForTimeout(600);
        await page.screenshot({ path: path.join(process.env.SHOTS, `${name}-${size.width}.png`), fullPage: true });
        await page.setViewportSize(size);
      };
      // Settings: no field to set a stop, one link to the place that has them
      // (ORCH-5017: the link sits on Limits, in the Money card, the row "Where each account stops")
      await open('#settings/limits');
      const link = k('settings-stops-link');
      await link.waitFor({ timeout: 30000 });
      must(await k('set-row-stops').locator('input, select, button').count() === 0, 'Settings still has a field for a stop');
      if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, `settings-${page.viewportSize().width}.png`), fullPage: true });
      await link.click();
      const frame = page.frameLocator('iframe.embed');
      const start = page.getByRole('button', { name: 'Start Usage' });  // its page server runs once started from the page
      await start.or(page.locator('iframe.embed')).first().waitFor({ timeout: 30000 });
      if (await start.isVisible()) await start.click();
      await frame.locator('[data-key="usage-started-today"]').waitFor({ timeout: 30000 });

      // the cards say one word: stops at, no stop, Stop reached
      const tile = id => frame.locator(`.usage-tile[data-acc="${id}"]`);
      const card = await tile(north).innerText();
      must(/Stop reached until \S/.test(card) && /5 hours 74% stops at 70%/.test(card) && /This week\s+61% of 100%/.test(card) && /Fable 48% stops at 48%/.test(card), 'the card does not say where NORTHWIND stops: ' + card);
      const said = await frame.locator('body').innerText();
      must(!/switches at|At its stop|takes helpers up to|own limit|How work is spread/i.test(said), 'the page still has an old word for a stop, or the spread');
      await shot('usage');

      // Change rules: a week stop typed, the 5 hours stop of HARBOR emptied, the Fable stop changed; one Save
      const field = (id, w) => frame.locator(`[data-f="acc:${id}:stop:${w}"]`);
      const bar = frame.locator('[data-save-bar]');
      await frame.locator('#edit').click();
      await field(north, 'week').waitFor({ timeout: 10000 });
      // ORCH-4919: every row is laid out the same whatever its name's length, and on a phone the Save bar ends above the tabs
      const rows = await frame.locator('.usage-erow').evaluateAll(list => list.map(r => {
        const top = r.querySelector('h3').getBoundingClientRect(), on = r.querySelector('input.switch').getBoundingClientRect();
        return [Math.round(on.top - top.top), Math.round(on.left - top.left)].join(',');
      }));
      must(rows.length > 1 && new Set(rows.map(r => r.split(',')[0])).size === 1, 'the rows of Change rules differ: ' + rows.join(' | '));
      const over = await frame.locator('.usage-erow').evaluateAll(list => list.filter(r => [...r.querySelectorAll('.usage-e-id .pill')].some(p => p.getBoundingClientRect().right > r.querySelector('.usage-e-id').getBoundingClientRect().right)).length);
      must(over === 0, 'a pill in Change rules lies over the stops beside it');
      const size = page.viewportSize();
      await page.setViewportSize({ width: 390, height: 844 });
      await page.waitForTimeout(600);
      const save = await frame.locator('[data-f=bar-save]').boundingBox(), barBox = await bar.boundingBox(), tabs = await page.locator('body > .tabbar').boundingBox();
      must(save && tabs && barBox.y + barBox.height <= tabs.y && save.y + save.height <= tabs.y, `the Save bar lies under the phone's tabs: ${JSON.stringify({ barBox, save, tabs })}`);
      if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, 'rules-phone-390.png') });
      await page.setViewportSize(size);
      must((await field(north, 'week').inputValue()) === '' && (await field(north, 'week').getAttribute('placeholder')) === 'No stop', 'NORTHWIND week shows a stop it does not have');
      must((await field(north, 'fable').inputValue()) === '48', 'the Fable stop of NORTHWIND is not 48');
      await field(north, 'week').fill('140');
      must(/at most 100%/.test(await bar.innerText()) && await frame.locator('[data-f=bar-save]').isDisabled(), 'a stop of 140 % can be saved');
      await field(north, 'week').fill('80');
      await field(north, 'fable').fill('50');
      await field(harbor, '5h').fill('');
      const words = await bar.innerText();
      for (const w of ['NORTHWIND stops at 80% (week)', 'NORTHWIND stops at 48% → 50% (Fable week)', 'HARBOR: 5 hours back to the default stop, 90% (was 90%)', '3 changes']) must(words.includes(w), `the Save bar does not say "${w}": ${words}`);
      await shot('rules');
      await frame.locator('[data-f=bar-save]').click();
      await frame.locator('#edit').waitFor({ state: 'visible', timeout: 30000 });
      await reload();
      await frame.locator('[data-key="usage-started-today"]').waitFor({ timeout: 30000 });
      must(/This week\s+61% of 80%/.test(await tile(north).innerText()), 'the week stop is gone after a reload');
      must(/5 hours 12% stops at 90% \(default\)/.test(await tile(harbor).innerText()), 'the emptied 5 hours stop does not say its default');
      must(/NORTHWIND: stops at 80% \(week\)/.test(await frame.locator('body').innerText()), 'the history does not say where NORTHWIND stops');
      await frame.locator('#edit').click();
      must((await field(harbor, '5h').inputValue()) === '' && (await field(harbor, '5h').getAttribute('placeholder')) === '90', 'the empty 5 hours stop does not show 90');
      must((await field(north, 'fable').inputValue()) === '50', 'the Fable stop did not stay at 50');
      // and a stop taken away again
      await field(north, 'week').fill('');
      await frame.locator('[data-f=bar-save]').click();
      await frame.locator('#edit').waitFor({ state: 'visible', timeout: 30000 });
      must(/This week\s+61% of 100%/.test(await tile(north).innerText()), 'the week stop did not go back to no stop');

      const text = await frame.locator('[data-key="usage-started-today"]').innerText();
      must(/4 helpers/.test(text) && /DM1-47/.test(text) && /HARBOR is next and had room/.test(text), 'Started today does not list the helpers with why');
    } finally {
      // the next click-through on this server has accounts of the same names: leave them no stops
      for (const a of own) for (const which of [['--period', '5h'], ['--period', 'week'], ['--model', 'fable']]) {
        try { orchAsPerson('usage', 'limit', a, 'none', ...which); } catch (e) { /* it has none */ }
      }
      await addonOff('usage');
      fs.rmSync(stub, { force: true });
    }
  },
};
