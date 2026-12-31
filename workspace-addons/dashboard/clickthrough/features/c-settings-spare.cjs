// ORCH-6409: Settings > Spare computers. Add a computer, choose the sign-in (which switches sending on), switch it
// off and on again, remove the computer; each step stays after a reload. A helper is refused at its own shell.
// ORCH-6711: ssh is a stand-in that reaches the address spare-mac only, so the swapped fields of the real case show.
const SSH = `#!/bin/sh
while [ $# -gt 0 ]; do case "$1" in -o) shift 2;; --) shift; break;; -*) shift;; *) break;; esac; done
[ "$1" = spare-mac ] || { echo "ssh: Could not resolve hostname $1: Name or service not known" >&2; exit 255; }
echo cores=8; echo load=0.5; echo disk_kb=99999999; echo mem_kb=9999999; echo sessions=0
`;

module.exports = {
  name: 'Settings Spare computers: add, choose the sign-in, off, on, remove',
  covers: ['page:settings/computers', 'spare.add', 'spare.use', 'spare.off', 'spare.on', 'spare.remove'],
  async run({ page, open, reload, act, must, python, shot, workspace }) {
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

    python([
      'import sys',
      'from pathlib import Path',
      'f = Path.home() / "bin" / "ssh"',   // the stand-in programs of the throw-away home
      'f.write_text(sys.argv[1]); f.chmod(0o755)',
    ].join('\n'), SSH);
    // with a light and a dark browser (the page has one look for both), wide and on a phone: nothing is cut off
    const everywhere = async (name, el) => {
      const was = page.viewportSize();
      for (const colorScheme of ['light', 'dark']) {
        await page.emulateMedia({ colorScheme });
        for (const [width, height] of [[1280, 900], [390, 844]]) {
          await page.setViewportSize({ width, height });
          const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
          must(over <= 0, `${name}: the page is ${over}px too wide at ${width}, ${colorScheme}`);
          for (const t of [k('spare-lost'), k('spare-help-spare-mac'), k('spare-swap-spare-mac')]) must(await t.isVisible(), `${name}: a text or the button is missing at ${width}, ${colorScheme}`);
          await shot(name + '-' + colorScheme, el, [[width, height]]);
        }
      }
      await page.setViewportSize(was);
      await page.emulateMedia({ colorScheme: null });
    };

    await open('#settings/computers');
    await k('spare-add').waitFor();
    must(await k('spare-switch').isDisabled(), 'the switch can be used before there is a computer');
    await k('spare-add').click();
    await dlg.getByLabel('Short name').fill('spare-mac');
    await dlg.getByLabel('Address').fill('studio');
    await act('spare.add', () => dlg.getByRole('button', { name: 'Add computer' }).click());
    // nobody clicks Check room: the page says by itself that the address is wrong, and what to look at
    await k('spare-help-spare-mac').waitFor();
    const row = await k('spare-row-spare-mac').innerText();
    must(/Not reached/.test(row) && /No computer is known by the address studio\. Look for a typing mistake/.test(row), 'the page does not say what is wrong with the address, but: ' + row);
    must(/short name spare-mac can be reached as an address/.test(row), 'the swap is not offered, but: ' + row);
    must(!(await k('spare-lost').count()), 'sending is off, but the page talks about what is sent');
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
    // on, and no computer can be reached: said after a reload too, without a click
    await k('spare-lost').waitFor();
    must(/On, but nothing is sent: no computer on the list can be reached\./.test(await k('spare-lost').innerText()), 'the page does not say that nothing is sent');
    await everywhere('not-reached', k('spare-sending'));

    await k('spare-swap-spare-mac').click();
    await k('spare-row-studio').getByText('Has room').waitFor();
    must(/spare-mac · up to 2 at once/.test(await k('spare-row-studio').innerText()), 'the address was not swapped');
    await k('spare-row-spare-mac').waitFor({state: 'detached'});  // the swap adds the new one first, then removes the old
    await k('spare-lost').waitFor({state: 'detached'});
    must(!(await k('spare-row-spare-mac').count()) && !(await k('spare-lost').count()), 'the old entry or the warning is still there after the swap');
    await reload();
    await k('spare-row-studio').waitFor();

    await act('spare.off', () => k('spare-switch').click());
    await reload();
    await k('spare-switch').waitFor();
    must(!(await on()), 'sending did not stay off');
    await k('spare-switch').click();
    await act('spare.on', () => dlg.getByRole('button', { name: 'Switch on' }).click());
    await reload();
    await k('spare-switch').waitFor();
    must(await on(), 'sending did not stay on');

    await k('spare-remove-studio').click();
    await act('spare.remove', () => dlg.getByRole('button', { name: 'Remove' }).click());
    await reload();
    await k('spare-add').waitFor();
    must(!(await k('spare-row-studio').count()), 'the computer is still listed after a reload');
    python('from pathlib import Path; (Path.home() / "bin" / "ssh").unlink()');
  },
};
