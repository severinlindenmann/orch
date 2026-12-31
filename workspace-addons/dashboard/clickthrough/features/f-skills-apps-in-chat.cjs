// Apps in Chat on the Skills page (ORCH-4673): a connected service whose answer brought a small app has its own switch.
// The row names every address the app can reach; On says "Without asking" and stays after a reload; an address that
// came since is named and still asks; Off takes the yes back.
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Skills page: Apps in Chat shows a service\'s app without asking, until it wants a new address',
  covers: ['addon.act', 'addon.start'],
  async run({ page, workspace, open, reload, act, must, orchAsPerson, until, addonOn, addonOff, shot }) {
    addonOn('skills');
    orchAsPerson('mcp', 'add', 'crm', '--', 'crm-server');
    orchAsPerson('mcp', 'add', 'notes', '--', 'notes-server');
    const file = path.join(workspace, '.orch', 'local', 'mcp-app-servers.json');
    // what orch keeps when an app comes (mcpapps.keep), with the addresses its page names
    const seen = addresses => {
      const doc = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : { servers: {} };
      doc.servers.crm = { ...(doc.servers.crm || {}), at: null, seen: addresses };
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(file, JSON.stringify(doc));
    };
    seen(['https://*.example.org', 'https://cdn.crm.example.com']);
    await open('#addon/skills');
    const start = page.locator('[data-key="page-start"]');
    await start.waitFor({ timeout: 60000 });
    await act('addon.start', () => start.click());
    await until(s => (s.services || []).some(x => x.addon === 'skills' && x.running === true), 'Skills running');
    await reload();
    const frame = page.frameLocator('iframe').first();
    const services = async () => { await frame.getByRole('tab', { name: /Connected services/ }).click(); };
    await services();
    const row = frame.locator('tr', { hasText: 'CRM' });
    await row.waitFor({ timeout: 30000 });
    const says = await row.innerText();
    must(says.includes('Its app can reach *.example.org (every address under it), cdn.crm.example.com'), 'the row does not name the addresses: ' + says);
    must(says.includes('Asks first'), 'a new app does not ask first: ' + says);
    must((await frame.locator('tr', { hasText: 'Notes' }).innerText()).includes('No apps'), 'a service with no app does not say so');
    await shot('asks');
    const sw = row.getByRole('switch', { name: 'Show apps from CRM in Chat without asking' });
    await act('addon.act', () => sw.click());
    await row.filter({ hasText: 'Without asking' }).waitFor({ timeout: 15000 });
    await reload();
    await services();
    must(await sw.isChecked(), 'the switch is off again after a reload');
    await shot('on');
    seen(['https://cdn.crm.example.com', 'https://new.example.com']);
    // the page's own list is up to 20 s old on a plain reload: ask for a new one, as a click does
    await page.frames().find(f => f !== page.mainFrame() && f.url().includes('skills')).evaluate(async () => { await fetch('/addon/skills/api/page?fresh=1'); });
    await reload();
    await services();
    await row.filter({ hasText: 'Asks for a new address' }).waitFor({ timeout: 15000 });
    must((await row.innerText()).includes('new.example.com (new, asks first)'), 'the new address is not marked');
    await act('addon.act', () => sw.click());
    await row.filter({ hasText: 'Asks first' }).waitFor({ timeout: 15000 });
    must(!(await sw.isChecked()), 'the switch is still on');
    await addonOff('skills');
  },
};
