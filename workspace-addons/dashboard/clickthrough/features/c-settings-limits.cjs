// ORCH-4150: the settings that were terminal-only, on Settings. Limits: a number is picked, saved and stays after a
// reload; Helpers working at once is the one number (ORCH-4530), with a line of what it means now, and Start waiting
// tickets by budget has no number of its own; a helper may lower a limit but not raise it (the same rule as the terminal). Safety rules: Protected machines are edited as a list, iPhone app
// builds is a choice. Finishing and review sits on What helpers may do; Problem reports become tickets on Report a
// problem. Every change is put back at the end.
module.exports = {
  name: 'Settings Limits and Safety rules: save, who may change, put back',
  covers: ['page:settings/limits', 'page:settings/safety', 'setting.set'],
  async run({ page, open, reload, act, must, orch }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const checked = async key => (await k(key).getAttribute('aria-checked')) === 'true';

    // Limits: every cap in one place, each with who may change it
    await open('#settings/limits');
    await k('set-row-workspace.auto_max').waitFor();
    must(!(await k('settings-live-max').count()), 'Helpers at once shows although no hard limit is set');
    must(/^Now: \d+ of 3 working/.test(await k('set-helpers-now').innerText()), 'Helpers working at once does not say what it means now');
    must((await k('settings-tab-limits').getAttribute('aria-current')) === 'page', 'the Limits tab is not marked');
    // who may change them is said once, at the top (ORCH-4802), and on no row
    await page.getByText('A helper may lower these; only you raise them.').waitFor();
    must(!(await k('set-who-workflow.prepare_daily_limit').count()), 'Tickets prepared per day repeats who may change it');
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

    // Start waiting tickets by budget: no number of its own, on or off
    const disp = k('set-switch-workflow.dispatcher');
    must(!(await checked('set-switch-workflow.dispatcher')), 'Start waiting tickets by budget is not off by default');
    await act('setting.set', () => disp.click());
    await reload();
    must(await checked('set-switch-workflow.dispatcher'), 'Start waiting tickets by budget did not stay on');
    // ORCH-5761: Automation does not run in this workspace, so the switch says so with the way to start it; off = nothing said
    must(/Nothing starts by itself until Automation runs/.test(await k('set-idle-workflow.dispatcher').innerText()), 'the switch is on and does not say that nothing starts');
    must(!(await k('set-num-workflow.dispatcher_helpers').count()), 'the budget start still has a number of its own');
    await act('setting.set', () => disp.click());
    await reload();
    must(!(await checked('set-switch-workflow.dispatcher')), 'Start waiting tickets by budget did not go back off');
    must(!(await k('set-idle-workflow.dispatcher').count()), 'the notice stays after the switch is off');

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
