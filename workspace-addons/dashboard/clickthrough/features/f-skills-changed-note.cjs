// ORCH-4114: a shared skill the admin added or changed since the person last looked shows as one row on Home with
// Got it; Got it clears it and it stays gone after a reload. The relay update is played by writing what it writes
// (.orch/secrets/shared.json and the skill folders), so no relay is needed.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Home names the shared skills that are new or changed since you last looked; Got it clears the note',
  covers: ['page:home', 'addon.act', 'addon.start'],
  async run({ page, open, reload, act, must, orch, workspace, until, addonOn, addonOff, shot }) {
    await addonOn('skills');
    const relay = taken => {
      const dir = path.join(workspace, '.orch', 'secrets');
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(path.join(dir, 'shared.json'), JSON.stringify({ version: 7, skills: Object.keys(taken), offered: taken }));
      for (const name of Object.keys(taken)) {
        const folder = path.join(workspace, '.agents', 'skills', name);
        fs.mkdirSync(folder, { recursive: true });
        fs.writeFileSync(path.join(folder, 'SKILL.md'), `---\nname: ${name}\ndescription: Shared by the admin for the sales team.\n---\n# ${name}\n`);
        fs.writeFileSync(path.join(folder, '.orch-shared'), '');
      }
    };
    relay({ 'crm-notes': 1 });
    orch('skills', 'needs', '--json');  // the first look: what is there now counts as seen, no note
    relay({ 'crm-notes': 2, 'sales-offer': 1 });
    const mine = s => (s.needs || []).find(n => n.source === 'skills' && n.kind === 'skills:changed');
    await open('#home');
    await until(mine, 'the skills note in the page state');
    const row = page.locator('[data-need-row^="skills:changed:"]');
    await row.waitFor({ timeout: 15000 });
    const text = await row.innerText();
    must(/2 new or changed skills since you last looked/.test(text), 'the note does not say how many skills: ' + text);
    must(/Sales offer \(new\)/.test(text) && /CRM notes \(changed\)/.test(text), 'the note does not name the skills: ' + text);
    await shot('home-note', row);
    // the Skills page tags the same skills New and Changed (its page started from the page, as a person does)
    await open('#addon/skills');
    const start = page.locator('[data-key="page-start"]');
    await start.waitFor({ timeout: 60000 });
    await act('addon.start', () => start.click());
    await until(s => (s.services || []).some(x => x.addon === 'skills' && x.running === true), 'Skills running');
    await reload();
    const frame = page.frameLocator('iframe').first();
    const offer = frame.locator('tr', { hasText: 'Sales offer' });
    await offer.waitFor({ timeout: 30000 });
    must(/New/.test(await offer.innerText()), 'the Skills page has no New tag on Sales offer: ' + await offer.innerText());
    must(/Changed/.test(await frame.locator('tr', { hasText: 'CRM notes' }).innerText()), 'the Skills page has no Changed tag on CRM notes');
    await shot('skills-page');
    await open('#home');
    await row.waitFor({ timeout: 15000 });
    await act('addon.act', () => row.getByRole('button', { name: 'Got it' }).click());
    await until(s => !mine(s), 'the skills note gone from the page state');
    await reload();
    must(!(await page.locator('[data-need-row^="skills:changed:"]').count()), 'the skills note is back after Got it and a reload');
    await addonOff('skills');
  },
};
