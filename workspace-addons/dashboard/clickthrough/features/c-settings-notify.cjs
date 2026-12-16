// ORCH-4150: Settings > Notifications. Tell me about: three switches, on by default, each stays after a reload;
// Where says where they go; Quiet hours from Off to 22:00 to 07:00, then a new end, then Off again. Only a person
// changes them (a helper at the terminal is refused).
module.exports = {
  name: 'Settings Notifications: tell me about, where, quiet hours',
  covers: ['page:settings/notify'],
  async run({ page, open, reload, act, must, orch }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    await open('#settings/notify');
    await k('settings-section-notify-what').waitFor();
    for (const key of ['notify.questions', 'notify.budget', 'notify.logins'])
      must((await k('set-switch-' + key).getAttribute('aria-checked')) === 'true', key + ' is not on by default');
    must(/turn on the relay|phone/i.test(await k('set-notify-where').innerText()), 'Where does not say where alerts go');
    await act('setting.set', () => k('set-switch-notify.budget').click());
    await reload();
    must((await k('set-switch-notify.budget').getAttribute('aria-checked')) === 'false', 'Budget nearly used did not stay off');
    await act('setting.set', () => k('set-switch-notify.budget').click());

    // quiet hours: Off -> 22:00 to 07:00 -> until 06:00 -> Off
    must((await k('set-quiet-from').inputValue()) === 'off', 'quiet hours are not off by default');
    await act('setting.set', () => k('set-quiet-from').selectOption('22:00'));
    await reload();
    must((await k('set-quiet-from').inputValue()) === '22:00' && (await k('set-quiet-to').inputValue()) === '07:00', 'quiet hours did not start 22:00 to 07:00');
    await act('setting.set', () => k('set-quiet-to').selectOption('06:00'));
    await reload();
    must((await k('set-quiet-to').inputValue()) === '06:00', 'the new end of quiet hours did not stay');
    let refused = false;
    try { orch('config', 'set', 'notify.quiet', 'off'); } catch { refused = true; }
    must(refused, 'a helper could turn quiet hours off');
    await act('setting.set', () => k('set-quiet-from').selectOption('off'));
    await reload();
    must((await k('set-quiet-from').inputValue()) === 'off' && !(await k('set-quiet-to').count()), 'Off did not end quiet hours');
  },
};
