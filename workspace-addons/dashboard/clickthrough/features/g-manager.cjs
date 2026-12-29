// Manager (ORCH-4697, draft A of ORCH-4685): a person turns it on, sets what a task may do, the always-asks list and
// the limit; looks at a task now; answers its question and takes back what it did; turns a role that has its own runner (ORCH-4699) on and off; Home has the short report. Each
// change is still there after a reload. At the end it is off again and everything is as before.
module.exports = {
  name: 'Manager: on, what each task may do, a role on and off, always asks, the limit, a look, a question, Undo, Home, off',
  covers: ['page:manager', 'manager.on', 'manager.may', 'manager.always', 'manager.limit', 'manager.check', 'manager.undo'],
  async run({ page, open, reload, act, must, python, seen, shot }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const sees = async parts => {  // `seen` only waits and gives the text back; this one fails
      const t = await seen(parts);
      for (const x of parts) must(t.includes(x), `the page does not say "${x}": ${t.slice(0, 600)}`);
    };
    const pressed = async key => (await k(key).getAttribute('aria-pressed')) === 'true';
    const wish = (title, level) => python('from pathlib import Path\nfrom orch import managerrights, managerservice, tickets\n'
      + `r = Path.cwd(); t = tickets.create(r, "${title}", "human:Severin")\n`
      + 'did = managerrights.handle(r, "low", [{"action": "ready", "ticket": t["key"], "why": "Only 1 ticket is ready to start."}], outside=False)\n'
      + 'managerservice.note(r, {"task": "low", "why": "clock", "ok": True, "found": [], "new": [], "did": did})\n'
      + `assert did[0]["how"] == "${level}", did`);

    await open('#home');
    must(!(await k('manager-card').count()), 'Home shows a report although the Manager is off');
    await open('#manager');
    await sees(['The Manager is off.', 'It looks at nothing and costs nothing.', 'Always asks you first', 'Spend more than the limit']);
    must((await page.locator('a.nav-item[aria-current=page]', { hasText: 'Manager' }).count()) === 1, 'the menu does not mark Manager');
    await shot?.('off');
    await act('manager.on', () => k('mgr-switch').click());
    await reload();
    must((await k('mgr-switch').getAttribute('aria-checked')) === 'true', 'the Manager did not stay on');
    await sees(['It uses no AI yet.']);

    // what a task may do; one that only tells offers no more
    must(!(await k('mgr-may-questions-alone').count()), 'Questions that wait offers Alone, although it only tells');
    await act('manager.may', () => k('mgr-may-low-alone').click());
    await reload();
    must(await pressed('mgr-may-low-alone'), 'Alone did not stay after a reload');
    await act('manager.always', () => k('mgr-always-out').uncheck());
    await reload();
    must(!(await k('mgr-always-out').isChecked()), 'the always-asks line did not stay off');
    await act('manager.always', () => k('mgr-always-out').check());

    // a role has one switch, and it is the one in Settings; "Set all to" leaves it
    must(await pressed('mgr-may-reviewer-off'), 'the Reviewer is on before anybody turned it on');
    must(!(await k('mgr-may-reviewer-ask').count()), 'the Reviewer offers Asks first');
    await act('manager.may', () => k('mgr-may-reviewer-alone').click());
    await reload();
    must(await pressed('mgr-may-reviewer-alone'), 'the Reviewer did not stay on');
    const reviewer = want => python('from pathlib import Path\nfrom orch import config, ownpasses\nr = Path.cwd()\n'
      + `assert (config.reviewer_on(r), ownpasses.wanted(r, "reviewer")) == (${want}, ${want})`);
    reviewer('True');
    await k('mgr-open-reviewer').click();
    await sees(['Nothing happens by itself yet', 'It goes on while the Manager is off.']);
    must(!(await k('mgr-look-reviewer').count()), 'the Reviewer offers Look now');
    await shot?.('role', k('mgr-task-reviewer'));
    await act('manager.may', () => k('mgr-may-reviewer-off').click());
    await reload();
    must(await pressed('mgr-may-reviewer-off'), 'the Reviewer did not stay off');
    reviewer('False');

    // the limit
    await k('mgr-tab-cost').click();
    await act('manager.limit', () => k('mgr-limit').selectOption('4'));
    await reload();
    must((await k('mgr-tab-cost').getAttribute('aria-selected')) === 'true', 'a reload left the Cost tab');
    must((await k('mgr-limit').inputValue()) === '4', 'the limit did not stay at $4');
    must(/of \$4\.00/.test(await k('mgr-n-used').innerText()), 'Used today does not show the limit');
    await shot?.('cost');

    // look now: the last look shows on the row
    await k('mgr-tab-tasks').click();
    await k('mgr-open-questions').click();
    await act('manager.check', () => k('mgr-look-questions').click());
    // the row is drawn again after the click's answer, later under load (#7112): wait for the words
    await k('mgr-task-questions').filter({ hasText: /(Found \d+|Nothing found) at / }).waitFor();

    // it did something alone: Undo once
    wish('Manager walk one', 'alone');
    await reload();
    await k('mgr-tab-did').click();
    await sees(['Only 1 ticket is ready to start.']);
    await shot?.('did');
    await act('manager.undo', () => page.locator('[data-mgr=undo]').first().click());
    await reload();
    await k('mgr-tab-did').click();
    must(!(await page.locator('[data-mgr=undo]').count()), 'Undo is still offered');
    await sees(['Undone']);

    // it asks: the question stands on the page, and the answer does it
    await k('mgr-tab-tasks').click();
    await act('manager.may', () => k('mgr-may-low-ask').click());
    wish('Manager walk two', 'asked');
    await reload();
    await sees(['Needs you', 'Manager walk two', 'Move it', 'Not now']);
    await shot?.('needs');
    await act('answer', () => k('mgr-needs').getByRole('button', { name: 'Move it' }).click());
    await reload();
    must(!(await k('mgr-needs').count()), 'the answered question still stands there');
    python('from pathlib import Path\nfrom orch import tickets\n'
      + 't = next(t for t in tickets.list_all(Path.cwd()) if t["title"] == "Manager walk two")\nassert t["status"] == "ready", t["status"]');

    // Home: the short report links here
    await open('#home');
    await k('manager-card').waitFor();
    must(/in the last day\./.test(await k('manager-words').innerText()), 'the report on Home says nothing');
    await shot?.('home');
    await k('manager-open').click();
    await k('mgr-switch').waitFor();

    // back as it was
    await k('mgr-tab-cost').click();
    await act('manager.limit', () => k('mgr-limit').selectOption('0'));
    await act('manager.on', () => k('mgr-switch').click());
    await reload();
    await sees(['The Manager is off.']);
    python('from pathlib import Path\nfrom orch import tickets\nr = Path.cwd()\n'
      + 'for t in tickets.list_all(r):\n    if t["title"].startswith("Manager walk"): tickets.set_status(r, t["id"], "dropped", "human:Severin")');
  },
};
