// Manager: own tasks, starting sets and earned permission (ORCH-4700): a person takes lines of the proposal, adds a
// task by one sentence and confirms the form, removes it, and accepts the offer to do one action alone. Each change
// is still there after a reload. At the end the Manager has none of it.
module.exports = {
  name: 'Manager: the proposal, a task from one sentence, the offer to act alone',
  covers: ['manager.add', 'manager.setup', 'manager.remove', 'manager.alone'],
  async run({ page, open, reload, act, must, python, seen, shot }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const own = () => page.locator('[data-key^="mgr-task-own-"]');
    await open('#manager');
    await k('mgr-proposal').waitFor();
    await page.locator('[data-mgr-kind]').selectOption('quiet');
    await shot?.('proposal');
    await act('manager.setup', () => k('mgr-setup-yes').click());
    await reload();
    must(!(await k('mgr-proposal').count()), 'the proposal is still there after it was taken');
    must((await own().count()) === 1, 'the proposed task is not in the list');

    await k('mgr-say').fill('Every Friday, tell me which tickets nobody touched');
    await k('mgr-read').click();
    await k('mgr-form').waitFor();
    must((await k('mgr-form-when').inputValue()) === 'week:4:08:00', 'the form does not say Friday');
    must((await k('mgr-form-may').inputValue()) === 'tell', 'the form does not say Tells me');
    must((await own().count()) === 1, 'the task was added before Add task');
    await k('mgr-form-may').selectOption('ask');
    await shot?.('form');
    await act('manager.add', () => k('mgr-add-yes').click());
    await reload();
    must((await own().count()) === 2, 'the new task did not stay');

    for (let left = 2; left; left--) {
      await own().first().locator('.mgr-name').click();
      await act('manager.remove', () => page.locator('[data-mgr=remove]').first().click());
      await reload();
    }
    must(!(await own().count()), 'a removed task is still there');

    // five yes answers in a row: the offer
    python('from pathlib import Path\nfrom orch import managerearn, managerrights, managerservice\nr = Path.cwd()\n'
      + 'managerservice.switch(r, True, "human:Severin")\nmanagerrights.set_level(r, "low", "ask", "human:Severin")\n'
      + 'for _ in range(managerearn.NEEDED): managerearn.yes(r, "low", "ready")');
    await reload();
    await seen(['You said yes 5 times in a row']);
    await shot?.('offer');
    await act('manager.alone', () => k('mgr-earn-yes-low-ready').click());
    await reload();
    await seen(['Does this alone']);
    await act('manager.alone', () => k('mgr-earn-back-low-ready').click());
    await reload();
    must(!(await k('mgr-earn-low-ready').count()), 'the permission is still shown after Ask me again');
    python('from pathlib import Path\nfrom orch import managerservice\nmanagerservice.switch(Path.cwd(), False, "human:Severin")');
  },
};
