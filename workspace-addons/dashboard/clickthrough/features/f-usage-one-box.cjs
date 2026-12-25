// ORCH-4912 (owner picked A): Usage shows at most one box above the accounts, and only when the person can or must
// know something. First open: "not started yet", never "stopped". Every account full: until when, who starts first,
// one button. One full and another in use: no box, the top line says it. Numbers that cannot be read on top of
// everything else: still one box. The account switcher is a stand-in (made-up accounts, no login); Usage is off again
// at the end.
const fs = require('node:fs');
const path = require('node:path');

const soon = h => new Date(Date.now() + h * 3600e3).toISOString();
const acct = (n, org, active, five, week, back) => ({
  number: n, email: `acct${n}@example.test`, organizationName: org, organizationUuid: `0000000${n}-0000-0000-0000-000000000000`,
  isOrganization: true, active, usageStatus: 'ok', threshold: 99.9,
  usage: { fiveHour: { pct: five, resetsAt: soon(back) }, sevenDay: { pct: week, resetsAt: soon(70), willLastToReset: true } },
  usageFetchedAt: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
});

module.exports = {
  name: 'Usage: one plain box when accounts are full, the top line when another took over, "not started yet" at first',
  covers: ['addon.start'],
  async run({ page, open, reload, act, must, until, home, workspace, orchAsPerson, addonOn, addonOff, slowOk, shot }) {
    const stub = path.join(home, 'bin', 'cswap'), answer = path.join(home, 'switcher.json');
    const say = accounts => fs.writeFileSync(answer, typeof accounts === 'string' ? accounts
      : JSON.stringify({ schemaVersion: 1, activeAccountNumber: accounts.find(a => a.active).number, accounts }));
    const frame = page.frameLocator('iframe.embed'), box = frame.locator('#loaded [data-box]');
    const boxes = () => frame.locator('#loaded .banner:not(.slim)').count();
    // the page as it is after a reload, once it says `words`
    const shows = async (where, words) => {
      for (let i = 0; i < 20; i++) {
        await reload();
        // drawn first, then looked at once: a line that is not there yet must not cost a long wait each round
        await frame.locator('#loaded .usage-tile').first().waitFor({ timeout: 15000 }).catch(() => {});
        const text = await frame.locator(where).first().innerText({ timeout: 1000 }).catch(() => '');
        if (words.test(text)) return text.replace(/\s+/g, ' ');
        await page.waitForTimeout(500);
      }
      throw new Error(`Usage never showed ${words}: ${(await frame.locator('#loaded').innerText().catch(() => '')).slice(0, 400)}`);
    };
    say([acct(1, 'NORTHWIND', true, 100, 61, 2.2), acct(2, 'HARBOR', false, 100, 38, 3.1)]);
    fs.writeFileSync(stub, `#!/bin/sh\n[ "$1 $2" = "list --json" ] && exec cat '${answer}'\nexit 3\n`);
    fs.chmodSync(stub, 0o755);
    // another click-through may have run Usage here: as on a computer where it never ran
    const seen = path.join(workspace, '.orch', 'run', 'last-seen.json');
    const forget = () => { try { const s = JSON.parse(fs.readFileSync(seen, 'utf8')); delete s.usage; fs.writeFileSync(seen, JSON.stringify(s)); } catch { /* never written */ } };
    try {
      forget();
      await addonOn('usage');
      slowOk(/\/addon\/usage\//);
      await open('#home');
      await until(s => (s.services || []).some(x => x.addon === 'usage' && x.running === false && x.last_seen === null), 'Usage never started');
      await open('#addon/usage');
      const notice = page.locator('[data-key="page-stopped"]');
      await notice.waitFor({ timeout: 30000 });
      const first = await notice.innerText();
      must(/^Usage is not started yet\./.test(first) && !/stopped/.test(first), 'the first open says: ' + first);
      await shot('first-open');
      orchAsPerson('usage', 'route', 'switch');
      orchAsPerson('usage', 'switching', 'on');
      await act('addon.start', () => page.getByRole('button', { name: 'Start Usage' }).click());

      // every account full: one box with the time and who starts first; no top line that says it again
      const full = await shows('[data-box]', /Both accounts are full until /);
      must(/go on by themselves when NORTHWIND starts again\. Nothing to do\./.test(full), 'the all-full box says: ' + full);
      must(await boxes() === 1 && await frame.locator('[data-status-line]').count() === 0, 'more than the one box when all are full');
      must(/In use · full until /.test(await frame.locator('.usage-tile', { has: page.locator('strong:text-is("NORTHWIND")') }).innerText()), 'the account in use does not say until when it is full');
      const add = frame.locator('[data-box-do="add-key"]');
      if (await add.count()) {  // a helper tool here can start on a key
        await add.click();
        await frame.locator('[data-key-add] input').first().waitFor({ timeout: 10000 });
        await shot('add-key');
        await reload();
        await box.waitFor({ timeout: 30000 });
      }
      await shot('all-full');

      // HARBOR took over: no box at all, NORTHWIND is said in the top line
      say([acct(1, 'NORTHWIND', false, 100, 61, 2.2), acct(2, 'HARBOR', true, 23, 44, 3.1)]);
      const line = await shows('[data-status-line]', /^HARBOR in use/);
      must(/NORTHWIND is full until .+ and comes back by itself$/.test(line), 'the top line says: ' + line);
      must(await boxes() === 0, 'a box shows although another account took over');
      await shot('one-full');

      // the numbers cannot be read: one box, and it does not claim that every account is full
      say('not json');
      const unread = await shows('[data-box]', /could not be read/);
      must(await boxes() === 1 && !/full|limit/.test(unread), 'unreadable numbers show: ' + unread);
      await shot('unread');
      say([acct(1, 'NORTHWIND', true, 10, 20, 2.2), acct(2, 'HARBOR', false, 5, 9, 3.1)]);
      await frame.locator('[data-box-do="again"]').click();  // readable again: the box goes with the click
      await box.waitFor({ state: 'detached', timeout: 20000 });
    } finally {
      await addonOff('usage');
      fs.rmSync(stub, { force: true });
      fs.rmSync(answer, { force: true });
    }
  },
};
