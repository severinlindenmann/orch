// Rules (ORCH-4334, the owner's draft B on ORCH-4109): one timeline of who changed what helpers may do. Two changes by
// people, one by a helper and one thing a rule did are written to the log; the page opens, People leaves the
// helper's change out, the switch "Show what the rules did" adds the rule's own line (and only under Everyone), a
// row opens in place to its Before, After and the way to change it, and it all is still there after a reload.
module.exports = {
  name: 'Rules: the timeline opens, filter by People, the switch shows what a rule did, a row opens',
  covers: ['page:rules'],
  async run({ page, open, reload, orchAsPerson, python, must, seen, text }) {
    orchAsPerson('config', 'set', 'workspace.protected_machines', 'prod-box', '--by', 'human:Severin');
    orchAsPerson('config', 'set', 'workflow.away', 'on', '--by', 'human:Anna');
    // off again at once (the log keeps both): left on, Auto Review stayed On for p-review-propose on this server (ORCH-4837)
    orchAsPerson('config', 'set', 'workflow.away', 'off', '--by', 'human:Severin');
    python('from orch import rulelog; import sys; from pathlib import Path; r = Path.cwd()\n'
      + 'rulelog.record(r, "review", "Second look on bigger work: on", "agent:standin", before="off", after="on")\n'
      + 'rulelog.record(r, "review", "Switched the Reviewer to unsure", "orch:review", kind="did", before="sure", after="unsure")');
    await open('#rules');
    await seen(['Every change to what helpers may do here, newest first, with who made it.', 'Protected machines', 'Away mode', 'Severin', 'Anna']);
    must(await page.locator('main h1', { hasText: 'Rules' }).count() === 1, 'the page has no Rules title');
    must((await page.locator('a.nav-item[aria-current=page]', { hasText: 'Rules' }).count()) === 1, 'the menu does not mark Rules');
    must(await page.locator('.rlog-item', { hasText: 'Second look on bigger work' }).count() === 1, 'the helper change is not in the list');
    must(await page.locator('.rlog-item', { hasText: 'Switched the Reviewer' }).count() === 0, 'what a rule did shows with the switch off');

    // People leaves the helper's change out
    // Anna's row: Settings home (c-settings-home) may have switched Away mode on the same server before, so the log
    // can hold more Away mode rows than this one (CI run 50559783073)
    const annaAway = () => page.locator('.rlog-item', { hasText: 'Away mode' }).filter({ hasText: 'Anna' });
    await page.getByRole('button', { name: 'People' }).click();
    must(await page.locator('.rlog-item', { hasText: 'Second look on bigger work' }).count() === 0, 'People still shows the helper change');
    must(await annaAway().count() === 1, 'People lost a change by a person');
    await page.getByRole('button', { name: 'Everyone' }).click();

    // the switch adds what the rule did
    await page.getByRole('switch', { name: /Show what the rules did/ }).check();
    must(await page.locator('.rlog-item.rlog-did', { hasText: 'Switched the Reviewer' }).count() === 1, 'the switch did not show what a rule did');
    must((await text()).includes('What a rule did'), 'the row has no "What a rule did" mark');

    // a row opens in place
    const row = annaAway();
    await row.locator('summary').click();
    const more = row.locator('.rlog-more');
    must((await more.innerText()).includes('Before') && (await more.innerText()).includes('Who can change this'), 'the opened row has no Before or Who can change this');
    must(await more.getByRole('link', { name: /Change in Settings/ }).count() === 1, 'the opened row has no way to change the rule');

    // a reload reads it again from the files
    await reload();
    await seen(['Protected machines', 'Away mode']);
  },
};
