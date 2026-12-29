// ORCH-6599, the owner's yes on the list of 1 Jan, on the real page: a pull request the merge queue sent back says so
// with its reason; a fix of the health check that did not pass says what it adds and why; after a subscription is moved
// by hand, "Keep my order" is a button and Undo takes it back. (Allow for a service: s-server-signin.cjs; Turn on for one
// add-on: d-addons-add.cjs; the start of an order: r-factory-idea-to-start.cjs.)
const fs = require('node:fs');
const path = require('node:path');

const soon = h => new Date(Date.now() + h * 3600e3).toISOString();
const acct = (n, org, active) => ({
  number: n, email: `acct${n}@example.test`, organizationName: org, organizationUuid: `0000000${n}-0000-0000-0000-000000000000`,
  isOrganization: true, active, usageStatus: 'ok', threshold: 99.9,
  usage: { fiveHour: { pct: 10, resetsAt: soon(3) }, sevenDay: { pct: 20, resetsAt: soon(70), willLastToReset: true } },
  usageFetchedAt: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
});

module.exports = {
  name: 'Sent back with its reason, why a fix did not pass, Keep my order with Undo',
  covers: ['addon.act'],
  async run({ page, open, reload, act, must, until, home, workspace, orch, python, addonOn, addonOff, slowOk, shot }) {
    const on = [];
    const turnOn = async n => { await addonOn(n); on.push(n); slowOk(new RegExp('/addon/' + n + '/')); await until(s => (s.addons || []).some(a => a.name === n), n + ' on'); };
    const frame = page.frameLocator('iframe.embed');
    const startPage = async n => {
      const start = page.locator('[data-key="page-start"]');
      await start.waitFor({ timeout: 60000 });
      await act('addon.start', () => start.click());
      await until(s => (s.services || []).some(x => x.addon === n && x.running === true), n + ' running');
    };
    const stub = path.join(home, 'bin', 'cswap'), answer = path.join(home, 'switcher.json');
    try {
      // 1. the queue took it out because its checks were red; GitHub itself still calls it ready
      const t = JSON.parse(orch('ticket', 'new', 'Price list export', '--json')), url = 'https://github.com/acme/shop/pull/42';
      orch('ref', 'add', t.id, url);
      await open('#home');
      await turnOn('pull-requests');
      python(`import json, sys
from pathlib import Path
from orch_pull_requests import poll, prstate, store
root, tid, url = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
pr = {"number": 42, "title": "Price list export", "url": url, "state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE",
      "mergeStateStatus": "CLEAN", "baseRefName": "develop", "headRefName": "feat/x", "headRefOid": "a" * 40,
      "updatedAt": "2026-11-17T09:00:00Z", "createdAt": "2026-11-16T09:00:00Z", "mergedAt": None, "author": {"login": "dev"},
      "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": [
          {"__typename": "CheckRun", "name": "test", "status": "COMPLETED", "conclusion": "SUCCESS"}]}}}}]}}
row = prstate.row("acme/shop", pr)
poll.once(root, fetch=lambda repo, numbers=None, with_open=True: {"open": [row], "linked": {42: row}, "own": True})
store.add(root, url, tid, "test", base="develop")
store.set_state(root, url, store.OUT, "Checks of #42 failed again after one rerun: lint, light. Fix it, push", red_head="a" * 40)`,
      workspace, t.id, url);
      await open('#addon/pull-requests');
      const pr = page.locator('tr', { hasText: 'Price list export' }).first();
      await pr.getByText('Sent back', { exact: true }).waitFor({ timeout: 60000 });
      must(/Its checks were red: lint, light\./.test(await pr.innerText()), 'the reason is not in the row: ' + await pr.innerText());
      await shot('sent-back', pr);

      // 2. a fix whose test failed
      await turnOn('skills');
      python(`import sys
from pathlib import Path
from orch_skills import checkup_core as c
change = {"files": [{"path": "SKILL.md", "after": "Ask for the currency."}]}
c.save(Path(sys.argv[1]), {"schema": c.SCHEMA, "id": "pr_walk6599a", "created_at": "2026-12-21T08:12:00Z",
  "checkup": {"ticket": "t_walk6599", "run": "r_walk6599"}, "kind": "skill.fix", "title": "Travel costs: name the currency",
  "plain": "Adds a step to Travel costs: ask for the currency when a receipt names none.", "likely": False, "evidence": [],
  "target": {"kind": "skill", "name": "travel-costs", "source": "workspace", "version": None}, "change": change,
  "change_sha256": c.change_sha256(change), "status": "proposed", "decided": None, "applied": None,
  "tests": {"state": "failed", "cases": [{"result": "worse", "plain": "The helper still wrote the amount without a currency."}],
            "ran_at": None, "hash": None}})`, workspace);
      await open('#addon/skills');
      await startPage('skills');
      await reload();
      const why = frame.getByText('The test failed: the helper still wrote the amount without a currency.');
      await why.waitFor({ timeout: 60000 });
      await frame.getByText('Adds a step to Travel costs: ask for the currency when a receipt names none.').waitFor({ timeout: 5000 });
      await shot('did-not-pass', why);

      // 3. a subscription moved by hand: one press keeps the order, Undo gives it back to the pace
      fs.writeFileSync(answer, JSON.stringify({ schemaVersion: 1, activeAccountNumber: 1, accounts: [acct(1, 'NORTHWIND', true), acct(2, 'HARBOR', false)] }));
      fs.writeFileSync(stub, `#!/bin/sh\n[ "$1 $2" = "list --json" ] && exec cat '${answer}'\nexit 3\n`);
      fs.chmodSync(stub, 0o755);
      const pace = () => JSON.parse(orch('usage', 'pace', '--json')).pace_order;
      await turnOn('usage');
      await open('#addon/usage');
      await startPage('usage');
      await reload();
      await frame.locator('#loaded .usage-tile').nth(1).waitFor({ timeout: 60000 });
      must(pace() === true, 'the order by pace is not on at first');
      await frame.locator('#edit').click();
      await frame.getByRole('button', { name: 'Use NORTHWIND later' }).click();
      await act('addon.act', () => frame.locator('[data-f="bar-save"]').click());
      const keep = frame.getByRole('button', { name: 'Keep my order' });
      await keep.waitFor({ timeout: 30000 });
      must(!/orch usage pace/.test(await frame.locator('body').innerText()), 'the page still shows a command to type');
      await shot('keep-my-order', keep);
      await act('addon.act', () => keep.click());
      const said = frame.getByText('Your order stays.').first();
      await said.waitFor({ timeout: 20000 });
      must(pace() === false, 'the order by pace is still on after Keep my order');
      await act('addon.act', () => frame.getByRole('button', { name: 'Undo' }).click());
      for (const end = Date.now() + 20000; pace() !== true && Date.now() < end;) await page.waitForTimeout(500);
      must(pace() === true, 'Undo did not turn the order by pace on again');
    } finally {
      await open('#home');
      for (const n of on) await addonOff(n);
      fs.rmSync(stub, { force: true });
      fs.rmSync(answer, { force: true });
    }
  },
};
