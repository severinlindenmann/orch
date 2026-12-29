// ORCH-6409: Settings > Spare computers. Add a computer, choose the sign-in (which switches sending on), switch it
// off and on again, remove the computer; each step stays after a reload. A helper is refused at its own shell.
module.exports = {
  name: 'Settings Spare computers: add, choose the sign-in, off, on, remove',
  covers: ['page:settings/computers', 'spare.add', 'spare.use', 'spare.off', 'spare.on', 'spare.remove'],
  async run({ page, open, reload, act, must, python, workspace }) {
    const k = key => page.locator(`[data-key="${key}"]`);
    const dlg = page.locator('dialog[open]');
    const on = async () => (await k('spare-switch').getAttribute('aria-checked')) === 'true';
    // a stored sign-in and an account Usage knows: what a person would have before this page
    python([
      'import json, sys, time',
      'from pathlib import Path',
      'from orch import keystore',
      'root = Path(sys.argv[1])',
      'keystore.add(root, "spare-key", "token", "made-up-sign-in-0123456789")',
      'd = root / ".orch" / "addons" / "usage"; d.mkdir(parents=True, exist_ok=True)',
      'row = {"account": "main", "week_used": 10, "week_cap": 100, "short_used": 5, "short_cap": 100}',
      'at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())',
      '(d / "budget.json").write_text(json.dumps({"schema": "orch.budget/1", "at": at, "accounts": [row]}))',
    ].join('\n'), workspace);

    await open('#settings/computers');
    await k('spare-add').waitFor();
    must(await k('spare-switch').isDisabled(), 'the switch can be used before there is a computer');
    await k('spare-add').click();
    await dlg.getByLabel('Short name').fill('spare-mac');
    await dlg.getByLabel('Address').fill('spare-mac.invalid');
    await act('spare.add', () => dlg.getByRole('button', { name: 'Add computer' }).click());
    await reload();
    await k('spare-row-spare-mac').waitFor();

    await k('spare-choose').click();
    must(/works without asking and can read it/.test(await dlg.innerText()), 'the sign-in window does not say what happens to the key');
    // the window preselects the first stored key, and an earlier click-through may have left one (ORCH-6671)
    await dlg.locator('select[name="key"]').selectOption('spare-key');
    await act('spare.use', () => dlg.getByRole('button', { name: 'Save and switch on' }).click());
    await reload();
    await k('spare-chosen').waitFor();
    const chosen = await k('spare-chosen').innerText();
    must(/spare-key/.test(chosen), 'the chosen sign-in is not shown after a reload, but: ' + chosen
      + ' · the server says ' + await page.evaluate(() => fetch('/api/spare').then(r => r.text())));
    must(await on(), 'sending is not on after choosing the sign-in');

    await act('spare.off', () => k('spare-switch').click());
    await reload();
    await k('spare-switch').waitFor();
    must(!(await on()), 'sending did not stay off');
    await k('spare-switch').click();
    await act('spare.on', () => dlg.getByRole('button', { name: 'Switch on' }).click());
    await reload();
    await k('spare-switch').waitFor();
    must(await on(), 'sending did not stay on');

    await k('spare-remove-spare-mac').click();
    await act('spare.remove', () => dlg.getByRole('button', { name: 'Remove' }).click());
    await reload();
    await k('spare-add').waitFor();
    must(!(await k('spare-row-spare-mac').count()), 'the computer is still listed after a reload');
  },
};
