// ORCH-4922 (owner's pick B): another computer that gives no answer for 3 minutes. Home names it on a line of its own
// with since when and Open Monitor, the Health card's Computers chip turns yellow, nothing is Blocked; both go by
// themselves when it answers again. Monitor is real; `ssh` is a stand-in here (first on PATH) that answers with a
// recorded probe or not at all, and the 3 minutes are made by moving the first missed look back in Monitor's files.
const fs = require('fs');
const path = require('path');

module.exports = {
  name: 'Home: a computer that does not answer has its own line and a yellow chip, and both go when it answers',
  covers: ['page:home'],
  async run({ page, open, reload, must, orch, orchAsPerson, addonOn, addonOff, until, home, workspace, shot }) {
    const files = path.join(workspace, '.orch', 'addons', 'monitor');
    const silent = path.join(home, 'silent'), ssh = path.join(home, 'bin', 'ssh');
    const answer = path.join(__dirname, '..', '..', '..', 'monitor', 'tests', 'fixtures', 'probe-linux-vps.txt');
    const change = (name, fn) => { const f = path.join(files, name), d = JSON.parse(fs.readFileSync(f, 'utf8')); fn(d); fs.writeFileSync(f, JSON.stringify(d)); };
    const row = page.locator('[data-key="need-monitor:no-answer-battlepad"]');
    const chip = page.locator('[data-addon-card]').filter({ hasText: 'Health' }).locator('.chip', { hasText: 'Computers:' });
    // the server gives an answer younger than 5 seconds as it is (VIEW_FRESH) and the card then keeps it for its minute:
    // reload only once the answer read before the change is older than that, so a newer one is read
    const reloadLater = async () => { await page.waitForTimeout(8000); await reload(); };
    const asks = s => (s.needs || []).some(n => n.id === 'monitor:no-answer-battlepad');
    try {
      await open('#home');
      must(!(await chip.count()), 'a Computers chip without Monitor');
      fs.writeFileSync(ssh, `#!/bin/sh\ncase " $* " in *" battlepad "*) [ -f "${silent}" ] && { echo "Connection timed out" >&2; exit 255; } ;; esac\ncat "${answer}"\n`, { mode: 0o755 });
      addonOn('pull-requests');  // its Health card and Monitor's are one
      addonOn('monitor');
      try { orchAsPerson('monitor', 'stop'); } catch { /* it did not run: this file looks by hand */ }
      await until(s => (s.addons || []).some(a => a.name === 'monitor'), 'Monitor on');
      await reload();
      await page.waitForTimeout(1500);
      must(!(await chip.count()), 'a Computers chip with no other computer');

      orchAsPerson('monitor', 'computer', 'add', 'battlepad', '--ssh', 'battlepad');
      orchAsPerson('monitor', 'computer', 'add', 'workhorse', '--ssh', 'workhorse');
      orch('monitor', 'tick');
      fs.writeFileSync(silent, '');
      orch('monitor', 'tick');  // the first missed look
      change('remote.json', d => { d.looks.battlepad.down_since -= 240; });
      change('state.json', d => { for (const [k, e] of Object.entries(d.episodes)) if (/^b-others-down\|/.test(k) && e.since) e.since -= 240; });
      orch('monitor', 'tick');
      await until(asks, 'Monitor\'s row for the silent computer');
      await reloadLater();
      await row.waitFor({ timeout: 20000 });
      must(/battlepad does not answer\s+Monitor · since (yesterday )?\d\d:\d\d\s+Open Monitor/.test(await row.innerText()), 'the line does not name it and since when: ' + await row.innerText());
      must(!/nothing to do/.test(await row.innerText()), 'the line says nothing to do');
      must(!(await page.locator('[data-key="blocked"] [data-need-row^="monitor:"]').count()), 'it is a row of Blocked now');
      await chip.filter({ hasText: '1 of 2 answers' }).waitFor({ timeout: 20000 });
      must(await page.locator('[data-addon-card] h2', { hasText: 'Health' }).count() === 1, 'two Health cards');
      must(/1 of 2 answers/.test(await chip.innerText()) && /warn/.test(await chip.getAttribute('class')), 'the chip is not yellow: ' + await chip.innerText());
      await shot('silent', row);

      fs.rmSync(silent);
      orch('monitor', 'tick');
      await until(s => !asks(s), 'the row gone after it answered');
      await open('#home');
      await row.waitFor({ state: 'detached', timeout: 20000 });
      await reloadLater();
      // the kept answer shows first, the newer one a few seconds later
      await chip.filter({ hasText: '2 of 2 answer' }).waitFor({ timeout: 20000 })
        .catch(async () => { throw new Error('the chip did not change back: ' + await chip.innerText()); });
      must(/good/.test(await chip.getAttribute('class')), 'the chip is not green again');
      await shot('answers', chip);
      await row.isVisible().then(v => must(!v, 'the line is still there'));
    } finally {
      for (const n of ['battlepad', 'workhorse']) { try { orchAsPerson('monitor', 'computer', 'remove', n); } catch { /* not added */ } }
      for (const n of ['monitor', 'pull-requests']) { try { await addonOff(n); } catch { /* not on */ } }
      fs.rmSync(silent, { force: true });
      fs.rmSync(ssh, { force: true });
    }
  },
};
