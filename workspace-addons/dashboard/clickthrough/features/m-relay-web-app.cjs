// The Web app row (ORCH-4190): Settings > Relay shows it only when the relay says the Web app is on here. One click
// turns it off for this workspace alone, one click turns it on again. No typed confirmation.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: turn the Web app off for this workspace and on again',
  covers: ['relay.web_app'],
  async run({ page, open, reload, act, must, text, orchAsPerson, workspace, standins, until }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    const saved = path.join(workspace, '.orch', 'run', 'relay', 'web-app.json');
    fs.rmSync(saved, { force: true });
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone'), 'the relay turned on');
    await open('#settings/phone');
    await page.locator('[data-key="phone-relay-address"]').waitFor({ timeout: 20000 });
    must(await page.locator('[data-key="phone-web-app"]').count() === 0, 'the Web app row shows before the relay says it is on');

    // The relay admin turned the Web app on. The stand-in relay must say so too: the inbox is read in the background,
    // that asks whoami, and a whoami without it removes the saved answer (ORCH-6120: the row never came).
    const said = await fetch(r.url + '/v1/me/web-app', { method: 'PUT',
      headers: { 'X-Orch-Workspace': r.workspace, Authorization: `Bearer ${r.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ off: false }) });
    must(said.ok, `the stand-in relay refused: ${said.status}`);
    // what whoami keeps of that answer (written here: the next background read may be minutes away)
    fs.mkdirSync(path.dirname(saved), { recursive: true });
    fs.writeFileSync(saved, JSON.stringify((await said.json()).web_app));
    await reload();
    const value = page.locator('[data-key="phone-web-app-value"]');
    await value.waitFor({ timeout: 20000 });
    must(/On: turned on by the relay admin, 14 Dec 2026/.test(await value.innerText()), 'the row does not say who turned it on and when');
    must(!/https:\/\//.test(await page.locator('[data-key="phone-web-app-meta"]').innerText()), 'the address shows https://');

    await act('relay.web_app', () => page.getByRole('button', { name: 'Turn off for this workspace' }).click());
    await page.getByText('Off for this workspace').first().waitFor({ timeout: 10000 });
    await act('relay.web_app', () => page.getByRole('button', { name: 'Turn on again' }).click());
    await page.getByText('On: turned on by the relay admin').first().waitFor({ timeout: 10000 });
  },
};
