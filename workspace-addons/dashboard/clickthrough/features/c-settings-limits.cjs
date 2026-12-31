// ORCH-4150: the settings that were terminal-only, on Settings. Limits: a number is picked, saved and stays after a
// reload; Helpers working at once is the one number (ORCH-4530), with a line of what it means now, and Start
// tickets by themselves has no number of its own; Never more than and Use of the weekly budget are set here too (ORCH-5017); a helper may lower a limit but not raise it (the same rule as the terminal). Safety rules: Protected machines are edited as a list, iPhone app
// builds is a choice. Finishing and review sits on What helpers may do; Problem reports become tickets on Report a
// problem. Every change is put back at the end.
module.exports = {
  name: 'Settings Limits and Safety rules: save, who may change, put back',
  covers: ['page:settings/limits', 'page:settings/safety', 'setting.set'],
  async run({ page, open, reload, act, must, orch }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const checked = async key => (await k(key).getAttribute('aria-checked')) === 'true';

    // Limits: every cap in one place, in three cards; who may change them is said once, on top (ORCH-5017)
    await open('#settings/limits');
    await k('set-row-workspace.auto_max').waitFor();
    must((await k('settings-live-max').inputValue()) === 'none', 'Never more than does not start at No limit');
    for (const part of ['limits-helpers', 'limits-money', 'limits-computer']) must(await k('settings-section-' + part).count(), 'Limits has no ' + part + ' card');
    must(/^Now: \d+ of 3 working/.test(await k('set-helpers-now').innerText()), 'Helpers working at once does not say what it means now');
    must((await k('settings-tab-limits').getAttribute('aria-current')) === 'page', 'the Limits tab is not marked');
    must(/A helper may lower these; only you raise them/.test(await k('set-limits-who').innerText()), 'Limits does not say who may change its numbers');
    must(!(await k('set-who-workflow.prepare_daily_limit').count()), 'Limits repeats who may change it under a row');
    must(await k('settings-prepare').locator('xpath=following-sibling::*[1]').getAttribute('data-key') === 'set-row-workflow.prepare_daily_limit', 'Prepare new tickets when I save does not sit beside its daily cap');
    const prep = k('set-num-workflow.prepare_daily_limit');
    must((await prep.inputValue()) === '30', 'Tickets prepared per day does not start at 30');
    await act('setting.set', () => prep.selectOption('20'));
    await reload();
    must((await prep.inputValue()) === '20', 'Tickets prepared per day did not stay at 20 after a reload');
    await act('setting.set', () => prep.selectOption('30'));
    await reload();
    must((await prep.inputValue()) === '30', 'Tickets prepared per day did not go back to 30');

    // a helper may lower Helpers working at once, but raising it is refused, as at the terminal
    let refused = false;
    try { orch('config', 'set', 'workspace.auto_max', '--', '5'); } catch { refused = true; }
    must(refused, 'a helper could raise Helpers working at once');
    must(/While 1 helper works/.test(orch('config', 'set', 'workspace.auto_max', '--', '1')), 'a helper could not lower Helpers working at once');
    // (a change at the terminal reaches an open page with the next full refresh: config.toml is no ticket file)
    const auto = k('set-num-workspace.auto_max');
    await act('setting.set', () => auto.selectOption('20'));
    await reload();
    must((await auto.inputValue()) === '20', 'the person could not raise Helpers working at once to 20');
    await act('setting.set', () => auto.selectOption('3'));
    await reload();
    must((await auto.inputValue()) === '3', 'Helpers working at once did not go back to 3');

    // Use of the weekly budget: set here as on Tickets > Queue; a helper may lower it, not raise it
    const cap = k('set-num-workflow.budget_cap_percent');
    must((await cap.inputValue()) === '100', 'Use of the weekly budget does not start at 100');
    await act('setting.set', () => cap.selectOption('80'));
    await reload();
    must((await cap.inputValue()) === '80', 'Use of the weekly budget did not stay at 80 after a reload');
    let capRefused = false;
    try { orch('config', 'set', 'workflow.budget_cap_percent', '--', '90'); } catch { capRefused = true; }
    must(capRefused, 'a helper could raise Use of the weekly budget');
    await act('setting.set', () => cap.selectOption('100'));
    await reload();
    must((await cap.inputValue()) === '100', 'Use of the weekly budget did not go back to 100');

    // Start tickets by themselves: no number of its own, on or off
    const disp = k('set-switch-workflow.dispatcher');
    must(!(await checked('set-switch-workflow.dispatcher')), 'Start tickets by themselves is not off by default');
    await act('setting.set', () => disp.click());
    await reload();
    must(await checked('set-switch-workflow.dispatcher'), 'Start tickets by themselves did not stay on');
    // ORCH-5761: Automation does not run in this workspace, so the switch says so with the way to start it; off = nothing said
    must(/Nothing starts by itself until Automation runs/.test(await k('set-idle-workflow.dispatcher').innerText()), 'the switch is on and does not say that nothing starts');
    must(!(await k('set-num-workflow.dispatcher_helpers').count()), 'the budget start still has a number of its own');
    await act('setting.set', () => disp.click());
    await reload();
    must(!(await checked('set-switch-workflow.dispatcher')), 'Start tickets by themselves did not go back off');
    must(!(await k('set-idle-workflow.dispatcher').count()), 'the notice stays after the switch is off');

    // Helpers give way to other programs (ORCH-6863): off by default, only a person switches it
    must(!(await checked('set-switch-workspace.helpers_priority')), 'Helpers give way to other programs is not off by default');
    await act('setting.set', () => k('set-switch-workspace.helpers_priority').click());
    await reload();
    must(await checked('set-switch-workspace.helpers_priority'), 'Helpers give way to other programs did not stay on');
    refused = false;
    try { orch('config', 'set', 'workspace.helpers_priority', '--', 'normal'); } catch { refused = true; }
    must(refused, 'a helper could take its own workspace back to normal priority');
    await act('setting.set', () => k('set-switch-workspace.helpers_priority').click());
    await reload();
    must(!(await checked('set-switch-workspace.helpers_priority')), 'Helpers give way to other programs did not go back off');

    // Safety rules (ORCH-4899): one closed line For software projects holds both rules; a reload closes it again
    const unfold = async () => {
      await k('settings-safety-software').waitFor();
      must(!(await k('set-row-workspace.protected_machines').isVisible()), 'For software projects is not closed at first');
      await k('settings-safety-software').click();
      await k('set-row-workspace.protected_machines').waitFor();
    };
    await open('#settings/safety');  // an old link: What helpers may do, at its last card (ORCH-4802)
    await unfold();
    must((await k('settings-tab-rules').getAttribute('aria-current')) === 'page', 'the old Safety rules link does not open What helpers may do');
    must(!(await k('settings-tab-safety').count()), 'Safety rules is still a tab of its own');
    // Protected machines as a list, Only you
    must(/Only you/.test(await k('set-who-workspace.protected_machines').innerText()), 'Protected machines does not say Only you');
    must(await k('set-machines-none').isVisible(), 'Protected machines does not start empty');
    await k('set-machines-open').click();
    await k('set-machines-text').fill('shop.example.com\nbooks.example.com');
    await act('setting.set', () => k('set-machines-save').click());
    must(await k('set-machines-list').isVisible(), 'saving a machine closed For software projects');
    await reload();
    must(/2 protected machines/.test(await k('settings-safety-software').innerText()), 'the closed line does not say how many machines are protected');
    await unfold();
    const list = await k('set-machines-list').innerText();
    must(/shop\.example\.com/.test(list) && /books\.example\.com/.test(list), 'the protected machines did not stay after a reload');
    // a helper cannot change them
    refused = false;
    try { orch('config', 'set', 'workspace.protected_machines', '--', ''); } catch { refused = true; }
    must(refused, 'a helper could clear the protected machines');
    await k('set-machines-open').click();
    await k('set-machines-text').fill('');
    await act('setting.set', () => k('set-machines-save').click());
    await reload();
    await unfold();
    must(await k('set-machines-none').isVisible(), 'the protected machines were not cleared');

    // iPhone app builds: Build server only, then back
    const ios = k('set-pick-workspace.ios_builds');
    const was = await ios.inputValue(), other = was === 'ci' ? 'here' : 'ci';
    await act('setting.set', () => ios.selectOption(other));
    await reload();
    must((await ios.inputValue()) === other, 'iPhone app builds did not stay after a reload');
    await unfold();
    await act('setting.set', () => ios.selectOption(was));
    await reload();
    must((await ios.inputValue()) === was, 'iPhone app builds did not go back');

    // Finishing and review on What helpers may do: a switch a helper may change too
    await open('#settings/rules');
    await k('settings-section-finishing').waitFor();
    const dec = 'set-switch-workflow.decision_first', on = await checked(dec);
    await act('setting.set', () => k(dec).click());
    await reload();
    must((await checked(dec)) === !on, 'Review cards start with the decision did not stay after a reload');
    await act('setting.set', () => k(dec).click());
    await reload();
    must((await checked(dec)) === on, 'Review cards start with the decision did not go back');

    // Report a problem: Problem reports become tickets, Only you turn this on
    await open('#settings/problems');
    await k('set-row-diag.report_tickets').waitFor();
    must(/Only you turn this on/.test(await k('set-who-diag.report_tickets').innerText()), 'Problem reports become tickets does not say who turns it on');
  },
};
