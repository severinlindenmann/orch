// An app's own domain from the dashboard (ORCH-3269, look A of ORCH-3167), with the stand-in sharing server: the
// app's Settings show Addresses with the default link and Add your own domain; the person types a domain, sees the
// DNS entries to add (with Copy) and the state "Waiting for your DNS entries", presses Check now and sees it
// working, also after a reload; Remove (confirmed) takes it away and the default link stays.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Publish: an app\'s own domain, added with the DNS guide, checked and removed in its settings',
  covers: ['app.domain.set', 'app.domain.check', 'app.domain.remove'],
  async run({ page, open, reload, act, must, orch, standins, home, workspace, until, viewHas, addonOff, shot }) {
    const p = standins.publish;
    orch('addon', 'add', 'publish', '--yes');
    orch('publish', 'connect', p.url, '--workspace', p.workspace, '--token', p.token);
    // In the workspace: the test home is under ~/.orch-test, a hidden folder, and publish refuses those.
    const folder = path.join(workspace, 'trip-plan');
    orch('publish', 'new', 'static', folder);
    orch('publish', 'app', folder);
    await open('#home');
    await until(s => (s.addons || []).some(a => a.name === 'publish'), 'Publish turned on and connected');
    await viewHas('publish', 'trip-plan');  // not the view kept from the click-through before
    await open('#addon/publish');
    // Settings is in the row's "…" menu (ORCH-3484): open the menu, then its Settings
    const more = () => page.getByRole('button', { name: 'More for trip-plan', exact: true }).first();
    const settings = () => page.locator('dialog.row-menu[open] [data-native="app-settings"][data-app-name="trip-plan"]');
    const win = page.locator('dialog.app-settings[open]').last();
    const openSettings = async () => {
      await win.waitFor({ state: 'hidden', timeout: 15000 }).catch(() => {});
      await more().waitFor({ timeout: 30000 });
      for (let i = 0; i < 4 && !(await win.count()); i++) {
        await more().click();
        await settings().click({ timeout: 5000 }).catch(() => {});
        await win.waitFor({ timeout: 5000 }).catch(() => {});
      }
      must(await win.count(), 'Settings opens no window');
    };
    const addresses = () => win.locator('[data-key="app-addresses"]');

    await openSettings();
    await addresses().getByText('Default link').waitFor({ timeout: 15000 });
    must((await addresses().innerText()).includes('/a/trip-plan'), 'the default link is not shown under Addresses');
    await addresses().getByRole('button', { name: 'Add your own domain' }).click();
    await addresses().locator('[data-key="app-domain"]').fill('https://Trip.Example.com/');
    await act('app.domain.set', () => addresses().getByRole('button', { name: 'Add domain' }).click());
    await addresses().locator('[data-domain="trip.example.com"]').waitFor({ timeout: 15000 });
    const guide = await addresses().innerText();
    must(guide.includes('Waiting for your DNS entries'), 'the new domain does not say it waits for its DNS entries');
    must(guide.includes('_orch-publish.trip.example.com') && guide.includes('203.0.113.10'), 'the DNS guide lacks the entries to add');
    must(await addresses().getByRole('button', { name: 'Copy the value of the TXT entry' }).count(), 'a DNS entry has no Copy');
    await shot('waiting', addresses());

    await reload();
    await openSettings();
    await addresses().getByText('Waiting for your DNS entries').waitFor({ timeout: 15000 });
    await act('app.domain.check', () => addresses().getByRole('button', { name: 'Check now' }).click());
    await addresses().getByText('Working').waitFor({ timeout: 15000 });
    must((await addresses().innerText()).includes('https://trip.example.com'), 'a working domain does not show its address');
    must(!(await addresses().getByRole('button', { name: 'Check now' }).count()), 'the DNS guide stays after the domain works');
    await shot('working', addresses());

    await reload();
    await openSettings();
    await addresses().getByText('Working').waitFor({ timeout: 15000 });
    await addresses().getByRole('button', { name: 'Remove trip.example.com' }).click();
    await act('app.domain.remove', () => page.locator('dialog[open]').getByRole('button', { name: 'Remove domain' }).click());
    await page.getByText('Removed trip.example.com.').first().waitFor({ timeout: 15000 });
    await openSettings();
    await addresses().getByRole('button', { name: 'Add your own domain' }).waitFor({ timeout: 15000 });
    must((await addresses().innerText()).includes('Default link'), 'the default link went with the domain');

    await win.getByRole('button', { name: 'Cancel' }).click();
    await win.waitFor({ state: 'hidden', timeout: 15000 }).catch(() => {});
    orch('publish', 'delete', 'trip-plan');
    fs.rmSync(folder, { recursive: true, force: true });   // the workspace as it was
    await addonOff('publish');   // off again, as the next click-through expects
  },
};
