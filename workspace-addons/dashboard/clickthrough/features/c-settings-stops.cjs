// ORCH-4397 (owner picked draft D): Settings > Limits (Money card, Change; ORCH-5017) shows every subscription with a Stop at row per window and
// per model week the account switcher reports; a stop typed there is saved when the field is left and stays after a
// reload; empty is no stop, or for the 5 hours the default 90 % (ORCH-4848). The Usage page lists which account each helper started on today, and why. The account
// switcher is a stand-in (made-up accounts, no login); the Usage add-on is off again at the end.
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
  name: 'Settings Your helper: stop per subscription and model; Usage: started today',
  covers: ['page:settings/agent', 'addon.act'],
  async run({ page, open, reload, act, must, home, workspace, orchAsPerson, python, addonOn, addonOff, slowOk }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const stub = path.join(home, 'bin', 'cswap');
    const answer = path.join(home, 'switcher.json');
    fs.writeFileSync(answer, JSON.stringify({ schemaVersion: 1, activeAccountNumber: 2,
      accounts: [acct(1, 'NORTHWIND', false, 74, 61, 48), acct(2, 'HARBOR', true, 12, 38, 22)] }));
    fs.writeFileSync(stub, `#!/bin/sh\n[ "$1 $2" = "list --json" ] && exec cat '${answer}'\nexit 3\n`);
    fs.chmodSync(stub, 0o755);
    try {
      addonOn('usage');
      slowOk(/\/addon\/usage\//);
      const list = JSON.parse(orchAsPerson('usage', 'list', '--json'));
      const id = label => list.accounts.find(a => a.label === label).id;
      const [north, harbor] = [id('NORTHWIND'), id('HARBOR')];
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

      // ORCH-5017: the stops sit on Limits, in the Money card: Change opens them under it
      const stopsOpen = async () => { await k('set-stops-open').waitFor({ timeout: 30000 }); if ((await k('set-stops-open').getAttribute('aria-expanded')) !== 'true') await k('set-stops-open').click(); await k('settings-section-stops').waitFor({ timeout: 30000 }); };
      await open('#settings/limits');
      await stopsOpen();
      // the page server may hold Settings as it was before the stops above: a settings file change makes it read again
      for (let i = 0; i < 20 && (await k(`settings-stop-${north}-fable`).inputValue().catch(() => '')) !== '48'; i++) {
        const now = new Date(); fs.utimesSync(path.join(workspace, '.orch', 'config.toml'), now, now);
        await page.waitForTimeout(500);
        await reload();
        await stopsOpen();
      }
      if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, `settings-${page.viewportSize().width}.png`), fullPage: true });
      const field = k(`settings-stop-${north}-week`);
      must((await field.inputValue()) === '', 'NORTHWIND week shows a stop it does not have');
      must((await k(`settings-stop-${north}-fable`).inputValue()) === '48', 'the Fable stop of NORTHWIND is not 48');
      must(/Past its stop/.test(await k(`settings-stops-${north}`).innerText()), 'NORTHWIND past its 5-hour stop says nothing');

      // a stop typed and left: saved, marked, and still there after a reload; then empty again = no stop
      await field.fill('80');
      await act('addon.act', () => field.press('Tab'));
      await page.getByText('✓ Saved').first().waitFor();
      await reload(); await stopsOpen();
      must((await k(`settings-stop-${north}-week`).inputValue()) === '80', 'the week stop did not stay at 80 after a reload');
      await k(`settings-stop-${north}-week`).fill('');
      await act('addon.act', () => k(`settings-stop-${north}-week`).press('Tab'));
      await reload(); await stopsOpen();
      must((await k(`settings-stop-${north}-week`).inputValue()) === '', 'the week stop did not go back to no stop');

      // an emptied 5 hours stop goes back to the default Usage applies, shown in the field and marked
      const five = k(`settings-stop-${harbor}-5h`);
      const fiveRow = page.locator('[data-key="settings-stop-row"]').filter({ has: five });
      must((await five.inputValue()) === '90' && !/default/.test(await fiveRow.innerText()), 'an own 5 hours stop of 90 is marked as the default');
      await five.fill('');
      await act('addon.act', () => five.press('Tab'));
      await fiveRow.locator('.stop-saved').waitFor();
      must(await fiveRow.locator('.stop-box').evaluate(b => [...b.children].every(c => c.getBoundingClientRect().left >= b.getBoundingClientRect().left - 1
        && c.getBoundingClientRect().right <= b.getBoundingClientRect().right + 1)), 'Saved and default do not fit beside the 5 hours field');
      if (process.env.SHOTS) await fiveRow.screenshot({ path: path.join(process.env.SHOTS, `row-saved-${page.viewportSize().width}.png`) });
      await reload(); await stopsOpen();
      must((await five.inputValue()) === '' && (await five.getAttribute('placeholder')) === '90', 'the empty 5 hours stop does not show 90');
      must(/default/.test(await fiveRow.innerText()), 'the empty 5 hours stop is not marked as the default');
      if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, `settings-default-${page.viewportSize().width}.png`), fullPage: true });

      // the Usage page: the split and every start with its why
      await open('#addon/usage');
      const frame = page.frameLocator('iframe.embed');
      const start = page.getByRole('button', { name: 'Start Usage' });  // its page server runs once started from the page
      await start.or(page.locator('iframe.embed')).first().waitFor({ timeout: 30000 });
      if (await start.isVisible()) await start.click();
      await frame.locator('[data-key="usage-started-today"]').waitFor({ timeout: 30000 });
      const text = await frame.locator('[data-key="usage-started-today"]').innerText();
      must(/4 helpers/.test(text) && /DM1-47/.test(text) && /HARBOR is next and had room/.test(text), 'Started today does not list the helpers with why');
      if (process.env.SHOTS) {
        const box = await page.locator('iframe.embed').boundingBox();
        const h = await frame.locator('body').evaluate(b => b.scrollHeight);
        await page.setViewportSize({ width: page.viewportSize().width, height: Math.ceil(box.y + h + 40) });
        await page.waitForTimeout(600);
        await page.screenshot({ path: path.join(process.env.SHOTS, `usage-${page.viewportSize().width}.png`), fullPage: true });
      }
    } finally {
      await addonOff('usage');
      fs.rmSync(stub, { force: true });
    }
  },
};
