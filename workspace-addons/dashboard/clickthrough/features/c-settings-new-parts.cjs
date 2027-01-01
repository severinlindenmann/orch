// ORCH-4150 part B: When helpers ask you (What helpers may do) is edited line by line, stays after a reload and
// goes back to orch's default list; a helper cannot change it. Model for each kind of work (Your helper) is
// picked per kind and put back; a helper that takes no model gets one line instead (ORCH-4891). Limits starts with the budget line (no account reports here: each has its own stop or limit).
const fs = require('node:fs');
const path = require('node:path');
module.exports = {
  name: 'Settings: when helpers ask you, what finished work must show, model for each kind of work, budget line',
  covers: ['askwhen.set', 'askwhen.reset', 'prooflist.set', 'prooflist.reset'],
  async run({ page, open, reload, act, must, orch, shot, workspace }) {
    const k = key => page.locator(`[data-key="${key}"]`);

    // When helpers ask you: orch's default list first
    await open('#settings/rules');
    await k('settings-card-ask-when').waitFor();
    must(/default list/.test(await k('set-ask-whose').innerText()), 'the default list is not named as orch’s');
    await k('set-ask-open').click();
    await k('set-ask-text').fill('Anything that costs money\nNew words on screen');
    await act('askwhen.set', () => k('set-ask-save').click());
    await reload();
    const list = await k('set-ask-list').innerText();
    must(/New words on screen/.test(list) && /costs money/.test(list), 'the list did not stay after a reload');
    must(/Your list/.test(await k('set-ask-whose').innerText()), 'the saved list is not shown as yours');
    // a helper cannot change it
    let refused = false;
    try { orch('config', 'ask-when', 'set', '--', 'Nothing'); } catch { refused = true; }
    must(refused, 'a helper could change when helpers ask');
    // back to orch's default list, after one question
    await k('set-ask-reset').click();
    await act('askwhen.reset', () => page.getByRole('button', { name: 'Use the default list' }).click());
    await reload();
    must(/default list/.test(await k('set-ask-whose').innerText()), 'Back to orch’s default list did not stay');
    // ORCH-5451: a list saved as Windows-1252 cannot be read: the page names it, never shows the default list as in force
    fs.writeFileSync(path.join(workspace, '.orch', 'ask-when.md'), Buffer.from('- Pr\u00fcfe zuerst\n', 'latin1'));
    await reload();
    must(/not saved as UTF-8/.test(await k('set-ask-unreadable').innerText()), 'a list orch cannot read is not named');
    must(!(await k('set-ask-list').count()) && !(await k('set-ask-open').count()), 'the default list or Edit is shown for a list orch cannot read');
    await shot('ask-unreadable', k('settings-card-ask-when'));
    await k('set-ask-reset').click();
    await act('askwhen.reset', () => page.getByRole('button', { name: 'Use the default list' }).click());
    await reload();
    must(/default list/.test(await k('set-ask-whose').innerText()), 'a list orch cannot read could not be put back');

    // ORCH-4329: What finished work must show: orch's list, a slip is named, the saved list stays, a helper cannot
    const first = await k('set-proof-list').innerText();
    must(/Code: pull request, tests/.test(first) && /understood all/.test(await k('set-proof-said').innerText()), 'orch’s own list of evidence is not shown');
    await shot('proof-list', k('settings-card-proof-list'));
    await k('set-proof-open').click();
    await k('set-proof-text').fill('code: pull request, tets\nscreen: pull request, pictures');
    await shot('proof-edit', k('settings-card-proof-list'));
    await act('prooflist.set', () => k('set-proof-save').click());
    await reload();
    must(/“tets” at code.*default counts there/s.test(await k('set-proof-said').innerText()), 'a word orch does not know is not named');
    must(/Screen: pull request, pictures/.test(await k('set-proof-list').innerText()), 'the saved evidence list did not stay after a reload');
    await shot('proof-slip', k('settings-card-proof-list'));
    refused = false;
    try { orch('config', 'proof-list', 'set', '--', 'code: nothing'); } catch { refused = true; }
    must(refused, 'a helper could change what finished work must show');
    await k('set-proof-reset').click();
    await act('prooflist.reset', () => page.getByRole('button', { name: 'Use the default list' }).click());
    await reload();
    must(/default list/.test(await k('set-proof-whose').innerText()), 'the evidence list did not go back to orch’s');

    // Model for each kind of work: the demo's own helper takes no model, so there is no list, only the one line
    await open('#settings/helper');
    const small = k('set-pick-models.small_bug');
    must((await k('settings-card-models').innerText()).trim() === 'This tool uses its own model.', 'a helper without models does not say so');
    must(!(await small.count()), 'a model list is offered for a helper that takes none');
    await shot('own-model', k('settings-card-models'));
    // a helper that takes a model (its stand-in program): Small bug on the small model, then orch picks again
    await act('config.agent', () => page.locator('input[name="settings-agent"]:not([value="standin"]):not([disabled])').first().click());
    await reload();
    await small.waitFor({ timeout: 20000 });
    await shot('model-list', k('settings-card-models'));
    must((await small.inputValue()) === 'auto', 'Small bug does not start on orch picks');
    await act('setting.set', () => small.selectOption('haiku'));
    await reload();
    must((await small.inputValue()) === 'haiku', 'the model for small bugs did not stay after a reload');
    await act('setting.set', () => small.selectOption('auto'));
    await reload();
    must((await small.inputValue()) === 'auto', 'the model for small bugs did not go back to orch picks');
    // the demo's helper again, for the click-throughs after this one: the list goes away
    await act('config.agent', () => k('settings-agent-standin').click());
    await reload();
    await k('set-models-own').waitFor({ timeout: 20000 });

    // Limits: Use of the weekly budget sits in the Money card (ORCH-5017)
    await open('#settings/limits');
    must(/Use of the weekly budget/.test(await k('settings-section-limits-money').innerText()), 'Use of the weekly budget is missing on Limits');
  },
};
