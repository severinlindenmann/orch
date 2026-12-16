// ORCH-4150: the settings that were terminal-only, on Settings. Limits: a number is picked, saved and stays after a
// reload; Start waiting tickets by budget shows its helper count only while it is on; a helper may lower a limit but
// not raise it (the same rule as the terminal). Safety rules: Protected machines are edited as a list, iPhone app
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
    await k('settings-live-max').waitFor();
    must((await k('settings-tab-limits').getAttribute('aria-current')) === 'page', 'the Limits tab is not marked');
    must(/Helpers may only make it stricter/.test(await k('set-who-workflow.prepare_daily_limit').innerText()), 'Tickets prepared per day does not say who may change it');
    const prep = k('set-num-workflow.prepare_daily_limit');
    must((await prep.inputValue()) === '30', 'Tickets prepared per day does not start at 30');
    await act('setting.set', () => prep.selectOption('20'));
    await reload();
    must((await prep.inputValue()) === '20', 'Tickets prepared per day did not stay at 20 after a reload');
    await act('setting.set', () => prep.selectOption('30'));
    await reload();
    must((await prep.inputValue()) === '30', 'Tickets prepared per day did not go back to 30');

    // a helper may lower Helpers orch starts by itself, but raising it is refused, as at the terminal
    let refused = false;
    try { orch('config', 'set', 'workspace.auto_max', '--', '5'); } catch { refused = true; }
    must(refused, 'a helper could raise Helpers orch starts by itself');
    must(/at most 1 helper/.test(orch('config', 'set', 'workspace.auto_max', '--', '1')), 'a helper could not lower Helpers orch starts by itself');
    // (a change at the terminal reaches an open page with the next full refresh: config.toml is no ticket file)
    const auto = k('set-num-workspace.auto_max');
    await act('setting.set', () => auto.selectOption('3'));
    await reload();
    must((await auto.inputValue()) === '3', 'the person could not raise Helpers orch starts by itself');
    await act('setting.set', () => auto.selectOption('2'));
    await reload();
    must((await auto.inputValue()) === '2', 'Helpers orch starts by itself did not go back to 2');

    // Start waiting tickets by budget: its helper count shows only while it is on
    const disp = k('set-switch-workflow.dispatcher');
    must(!(await checked('set-switch-workflow.dispatcher')), 'Start waiting tickets by budget is not off by default');
    must(!(await k('set-num-workflow.dispatcher_helpers').count()), 'the helper count shows while the budget start is off');
    await act('setting.set', () => disp.click());
    await reload();
    must(await checked('set-switch-workflow.dispatcher'), 'Start waiting tickets by budget did not stay on');
    must(await k('set-num-workflow.dispatcher_helpers').isVisible(), 'the helper count does not show while it is on');
    await act('setting.set', () => disp.click());
    await reload();
    must(!(await checked('set-switch-workflow.dispatcher')), 'Start waiting tickets by budget did not go back off');

    // Safety rules: Protected machines as a list, Only you
    await open('#settings/safety');
    await k('set-row-workspace.protected_machines').waitFor();
    must(/Only you/.test(await k('set-who-workspace.protected_machines').innerText()), 'Protected machines does not say Only you');
    must(await k('set-machines-none').isVisible(), 'Protected machines does not start empty');
    await k('set-machines-open').click();
    await k('set-machines-text').fill('shop.example.com\nbooks.example.com');
    await act('setting.set', () => k('set-machines-save').click());
    await reload();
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
    must(await k('set-machines-none').isVisible(), 'the protected machines were not cleared');

    // iPhone app builds: Build server only, then back
    const ios = k('set-pick-workspace.ios_builds');
    const was = await ios.inputValue(), other = was === 'ci' ? 'here' : 'ci';
    await act('setting.set', () => ios.selectOption(other));
    await reload();
    must((await ios.inputValue()) === other, 'iPhone app builds did not stay after a reload');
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
