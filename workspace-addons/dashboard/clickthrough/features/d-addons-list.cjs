// Settings > Add-ons lists every installed add-on, drawn on screen (ORCH-2580). Twice the person's picture showed
// the tab blank under the tabs while the page held the list (ORCH-1117, the Management workspace on release 55), so
// this checks what is drawn, not only what is in the page: each row has a size and is the thing on top at its own spot.
// The demo home is set up like a long-used workspace: eight add-ons on, Relay and Publish among them (the Relay tab
// shows), and the tab is reached in each way a person does: a tab click, the address, Back from another tab, a reload.
// At the end the add-ons it turned on are off again: the next click-through on the same server expects them off
// (ORCH-2853: Focus left on made q-docs read "On" and hid the Chat info beside the Focus panel).
const ON = ['automation', 'factory', 'focus', 'lessons', 'pull-requests', 'sync', 'relay', 'publish'];

module.exports = {
  name: 'Add-ons: every installed add-on is listed and drawn, however the tab is opened',
  covers: ['page:settings/addons'],
  async run({ page, open, reload, must, addonOn, addonOff, until, settle }) {
    await open('#home');
    const before = await until(() => true, 'the state');
    const wasOn = new Set((before.settings?.addons || []).filter(a => a.active).map(a => a.name));
    for (const name of ON) await addonOn(name);
    const st = await until(s => ON.every(n => (s.settings?.addons || []).some(a => a.name === n && a.active)), 'eight add-ons on');
    const installed = st.settings.addons.filter(a => a.name !== 'dashboard').map(a => a.name);
    must(installed.length >= ON.length, 'the state lists ' + installed.length + ' add-ons');

    const drawn = async how => {
      // ORCH-4319: the one add-on list is the Add-ons tab itself (#settings, and #settings/addons shows it too)
      const panel = page.locator('#settings-panel-home');
      await page.getByRole('heading', { name: 'Add-ons', exact: true }).waitFor({ timeout: 20000 });
      must(/#settings(\/addons)?$/.test(page.url()), how + ': not the Add-ons page: ' + page.url());
      for (const name of installed) {
        const row = panel.locator(`[data-key="settings-row-${name}"]`);
        must(await row.count() === 1, `${how}: no row for ${name}`);
        await row.evaluate(el => el.scrollIntoView({ block: 'center' }));
        // what the window draws at the row's own spot is the row (or inside it): not covered, not without a size
        const hit = await row.evaluate(el => {
          const b = el.getBoundingClientRect();
          if (b.width < 200 || b.height < 20) return `no size (${Math.round(b.width)}x${Math.round(b.height)})`;
          const top = document.elementFromPoint(b.left + 24, b.top + b.height / 2);
          return top && el.contains(top) ? true : top ? 'covered by ' + top.outerHTML.slice(0, 120) : 'nothing drawn';
        });
        must(hit === true, `${how}: ${name}: ${hit}`);
      }
    };

    await open('#settings/about');
    await page.locator('#settings-panel-about').waitFor();
    await page.locator('[data-key="settings-tab-home"]').click();
    await settle();
    await drawn('a click on the Add-ons tab');
    await page.waitForTimeout(2500);  // at least one redraw from the next state
    await drawn('after a redraw');
    await open('#settings/about');
    await page.locator('#settings-panel-about').waitFor();
    await page.goBack();
    await settle();
    await drawn('Back from About');
    await open('#settings/addons');
    await drawn('by address');
    await reload();
    await drawn('after a reload');
    for (const name of ON) if (!wasOn.has(name)) await addonOff(name);
  },
};
